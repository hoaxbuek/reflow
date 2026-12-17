"""Cache-first weekly growth report.

Summarizes recent cached games (trends, training goal progress, recurring
weaknesses) with evidence IDs. Missing timelines or stats are reported as
notices instead of being guessed.
"""
from datetime import datetime, timezone

from lol_agent.data_sources.cn import cached_history, timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.domain.economy import spending_review
from lol_agent.domain.swings import analyze
from lol_agent.features.training.models import (
    METRIC_LABELS, METRIC_UNITS, CsGoal, CsSample, death_count, started_ms,
)
from lol_agent.features.training.service import (
    _sample as training_sample, _server as training_server, training_note_key,
)
from lol_agent.security.identity import user_key

DEFAULT_LIMIT = 10
MAX_LIMIT = 20
REQUIRED_MATCHES = 3
DEATH_THRESHOLD = 5
CS_DEFICIT_THRESHOLD = -10
SWING_THRESHOLD = 300
HOARD_THRESHOLD = 1300


def _average(values):
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 1) if values else None


def _trend(values):
    """Recent three games minus the previous three (oldest -> newest order)."""
    window = values[-6:]
    if len(window) < 6 or None in window:
        return None
    return round((sum(window[3:]) - sum(window[:3])) / 3, 1)


def _training_sample_text(sample: dict) -> str:
    metric = sample.get("metric", "cs")
    if metric == "deaths":
        return f"整局死亡 {sample.get('player_value')} 次"
    if sample.get("delta") is None:
        return sample.get("reason") or "暂无法核对"
    label = METRIC_LABELS.get(metric, metric)
    return (f"10 分钟{label} {sample.get('player_value')} 对 {sample.get('opponent_value')}，"
            f"差值 {sample['delta']:+d}")


def _goal_rule_text(goal: dict) -> str:
    metric = goal.get("metric", "cs")
    threshold = goal.get("threshold", goal.get("max_deficit"))
    if metric == "deaths":
        return f"整局死亡不超过 {threshold} 次"
    label = METRIC_LABELS.get(metric, metric)
    unit = METRIC_UNITS.get(metric, "")
    return f"10 分钟{label}较对位最多落后 {threshold} {unit}"


def _training_section(db, user: str, memory, owners) -> dict:
    note = memory.goal(training_note_key(user))
    raw = None
    goal_owner = None
    for owner in owners:
        raw = memory.goal(owner)
        if raw:
            goal_owner = owner
            break
    if raw is None:
        return {"goal": None, "matches": [], "required": REQUIRED_MATCHES, "note": note,
                "mode": "cache", "available": True}
    try:
        goal = CsGoal.model_validate_json(raw)
    except ValueError:
        return {"goal": None, "matches": [], "required": REQUIRED_MATCHES, "note": note,
                "mode": "cache", "available": False,
                "notice": "缓存的训练目标无法解析，已跳过进度核对。"}
    history = cached_history.summaries(db, goal_owner, 20)
    result = {
        "goal": goal.model_dump(), "matches": [], "required": REQUIRED_MATCHES,
        "same_position": 0, "verified": 0, "met": 0, "unknown_times": 0,
        "note": note, "mode": "cache", "available": True,
    }
    if not any(str(row["game_id"]) == goal.baseline.game_id for row in history):
        result["notice"] = "基准局已不在缓存的近期 20 场战绩内，无法完整核对紧接着的三场。"
        return result
    newer = {}
    unknown_times = 0
    for row in history:
        game_id = str(row["game_id"])
        start = started_ms(row.get("started_at"))
        if start is None:
            unknown_times += 1
        elif start > goal.started_ms and game_id != goal.baseline.game_id:
            newer[game_id] = start
    matches = []
    same_position = 0
    for game_id in sorted(newer, key=newer.__getitem__):
        metadata, frames = cached_history.read(db, goal_owner, game_id)
        if metadata is None:
            matches.append(CsSample(game_id=game_id, metric=goal.metric, status="unavailable",
                                    reason="尚未同步这局的时间线"))
            continue
        try:
            if training_server(metadata).casefold() != goal.server.casefold():
                continue
            sample = training_sample(metadata, frames, goal.threshold, metric=goal.metric,
                                     expected_position=goal.baseline.position)
        except (ClientError, KeyError, TypeError, ValueError):
            sample = CsSample(game_id=game_id, metric=goal.metric, status="unavailable",
                              reason="缓存的时间线字段不完整")
        if sample.position is not None and sample.position != goal.baseline.position:
            continue
        matches.append(sample)
        if sample.position == goal.baseline.position:
            same_position += 1
        if same_position == REQUIRED_MATCHES:
            break
    verified = [sample for sample in matches if sample.status != "unavailable"]
    result.update({
        "matches": [sample.model_dump() for sample in matches],
        "same_position": same_position, "verified": len(verified),
        "met": sum(sample.status == "met" for sample in verified),
        "unknown_times": unknown_times,
    })
    return result


def _weaknesses(records, verified, sources):
    weaknesses = []
    notices = []
    available_records = [record for record in records if record["available"]]
    # Deaths: only use timelines that actually provide kill events.
    known_deaths = [(record, record["deaths"]) for record in available_records
                    if record.get("deaths") is not None]
    if len(known_deaths) < len(available_records):
        notices.append("部分对局时间线缺少击杀事件，死亡数未计入弱点分析。")
    high_deaths = [(record, value) for record, value in known_deaths if value >= DEATH_THRESHOLD]
    if len(high_deaths) >= 2:
        items = []
        for record, value in high_deaths:
            source = f"{record['game_id']}@deaths"
            sources[source] = f"{record['game_id']} 整局死亡 {value} 次"
            items.append(f"{record['game_id']} {value} 次 [{source}]")
        weaknesses.append({
            "id": "weakness:deaths", "kind": "deaths", "title": "死亡次数偏高",
            "text": (f"{len(high_deaths)}/{len(known_deaths)} 场死亡达到或超过 "
                     f"{DEATH_THRESHOLD} 次：" + "、".join(items) + "。"),
            "game_ids": [record["game_id"] for record, _ in high_deaths],
            "sources": [f"{record['game_id']}@deaths" for record, _ in high_deaths],
            "values": [value for _, value in high_deaths],
        })
    # CS deficit at the 10 minute snapshot.
    known_cs = [(record, record["cs_delta"]) for record in available_records
                if record.get("cs_delta") is not None]
    deficit = [(record, value) for record, value in known_cs if value <= CS_DEFICIT_THRESHOLD]
    if len(deficit) >= 2:
        items = []
        for record, value in deficit:
            source = record.get("source") or f"{record['game_id']}@10m"
            items.append(f"{record['game_id']} {value:+d} 刀 [{source}]")
        weaknesses.append({
            "id": "weakness:cs-deficit", "kind": "cs_deficit", "title": "10 分钟补刀持续落后",
            "text": (f"{len(deficit)}/{len(known_cs)} 场 10 分钟补刀差不超过 "
                     f"{CS_DEFICIT_THRESHOLD} 刀：" + "、".join(items) + "。"),
            "game_ids": [record["game_id"] for record, _ in deficit],
            "sources": [record.get("source") or f"{record['game_id']}@10m"
                        for record, _ in deficit],
            "values": [value for _, value in deficit],
        })
    # Gold swings: adjacent personal gold difference change within the timeline.
    swings = []
    for record, match, _frames in verified:
        result = analyze(match, "personal")
        if "error" in result:
            continue
        largest = result.get("largest") or {}
        if not {"before", "after"} <= largest.keys():
            continue
        change = largest["after"] - largest["before"]
        if abs(change) >= SWING_THRESHOLD:
            swings.append((record, largest, change))
    if len(swings) >= 2:
        items, swing_sources, game_ids = [], [], []
        for record, largest, change in swings:
            start = largest["start_ms"] // 60000
            end = largest["end_ms"] // 60000
            source = f"{record['game_id']}@gold-timeline"
            sources[source] = (f"{record['game_id']} 对位经济差 {start}–{end} 分钟 "
                               f"{largest['before']:+d} → {largest['after']:+d} 金币")
            items.append(f"{record['game_id']} {start}–{end} 分钟 {largest['before']:+d} → "
                         f"{largest['after']:+d}（变化 {change:+d}）[{source}]")
            swing_sources.append(source)
            game_ids.append(record["game_id"])
        weaknesses.append({
            "id": "weakness:gold-swings", "kind": "gold_swing", "title": "对位经济差大幅波动",
            "text": (f"{len(swings)} 场出现相邻分钟变化不少于 {SWING_THRESHOLD} 金币的经济波动："
                     + "、".join(items) + "。"),
            "game_ids": game_ids, "sources": swing_sources,
            "values": [change for _, _, change in swings],
        })
    # Unspent gold: only when cached frames include currentGold.
    hoarding, unspent_available = [], 0
    for record, match, _frames in verified:
        review = spending_review(match, threshold=HOARD_THRESHOLD)
        if "error" in review or review.get("code") == "unspent_missing":
            continue
        unspent_available += 1
        windows = review.get("hoarding") or []
        if windows:
            hoarding.append((record, windows))
    if verified and unspent_available == 0:
        notices.append("缓存时间线未提供逐分钟可用金币，未评估散金问题。")
    elif verified and unspent_available < len(verified):
        notices.append(f"{len(verified) - unspent_available} 场时间线缺少可用金币，"
                       f"散金分析只覆盖其余 {unspent_available} 场。")
    if len(hoarding) >= 2:
        items, hoard_sources, game_ids = [], [], []
        for record, windows in hoarding:
            for window in windows:
                source = window["source"]
                sources[source] = window["text"]
                items.append(f"{record['game_id']} {window['start_minute']}–{window['end_minute']} 分钟"
                             f"可用金币持续不少于 {HOARD_THRESHOLD}，最高 {window['peak']} [{source}]")
                hoard_sources.append(source)
            game_ids.append(record["game_id"])
        weaknesses.append({
            "id": "weakness:unspent-gold", "kind": "unspent_gold", "title": "可用金币长期未花掉",
            "text": f"{len(hoarding)} 场存在连续两分钟以上的散金时段：" + "、".join(items) + "。",
            "game_ids": game_ids, "sources": hoard_sources,
            "values": [len(windows) for _, windows in hoarding],
        })
    return weaknesses, notices


def _markdown_number(value, unit, *, signed=False):
    if value is None:
        return "暂无数据"
    if signed:
        return f"{value:+g} {unit}"
    return f"{value:g} {unit}"


def render_markdown(report: dict) -> str:
    lines = ["# Reflow 周报", ""]
    overview = report.get("overview") or {}
    lines.append(f"- 统计范围：最近 {report.get('limit')} 场配置，缓存 {overview.get('games', 0)} 场，"
                 f"已同步时间线 {overview.get('verified', 0)} 场，待同步 {overview.get('pending', 0)} 场")
    if report.get("generated_at"):
        lines.append(f"- 生成时间：{report['generated_at']}")
    lines.extend(["", "## 趋势变化"])
    trends = report.get("trends") or {}
    if not overview.get("verified"):
        lines.append("- 暂无可核对的对局时间线，未计算趋势。")
    else:
        averages = trends.get("average") or {}
        deltas = trends.get("trend") or {}
        for key, label, unit, signed in (("gold_delta", "10 分钟对位经济差", "金币", True),
                                         ("cs_delta", "10 分钟补刀差", "刀", True),
                                         ("deaths", "每局死亡数", "次", False)):
            average = averages.get(key)
            lines.append(f"- 平均{label}：{_markdown_number(average, unit, signed=signed)}")
            delta = deltas.get(key)
            if delta is None:
                lines.append("  - 最近三场相对之前三场：样本不足 6 场或有缺失，暂不能比较")
            else:
                note = "（负值表示死亡减少）" if key == "deaths" else "（正值表示改善）"
                lines.append(f"  - 最近三场相对之前三场：{delta:+g} {unit}{note}")
    lines.extend(["", "## 训练目标"])
    training = report.get("training") or {}
    goal = training.get("goal")
    if not goal:
        lines.append("- 尚未设置结构化训练目标。")
    else:
        lines.append(f"- 目标：{_goal_rule_text(goal)}")
        baseline = goal.get("baseline") or {}
        source = f" [{baseline['source']}]" if baseline.get("source") else ""
        lines.append(f"- 基准局 {baseline.get('game_id')}：{_training_sample_text(baseline)}{source}")
        if training.get("notice"):
            lines.append(f"- {training['notice']}")
        else:
            lines.append(f"- 进度：已确认 {training.get('same_position', 0)}/{training.get('required', 3)} 场"
                         f"同位置对局，核对了 {training.get('verified', 0)} 场，"
                         f"其中 {training.get('met', 0)} 场达标。")
            labels = {"met": "达标", "missed": "未达标", "unavailable": "无法判断"}
            for sample in training.get("matches", []):
                source = f" [{sample['source']}]" if sample.get("source") else ""
                lines.append(f"  - {sample.get('game_id')} · "
                             f"{labels.get(sample.get('status'), sample.get('status'))}："
                             f"{_training_sample_text(sample)}{source}")
        if training.get("unknown_times"):
            lines.append(f"- 另有 {training['unknown_times']} 场战绩缺少开局时间，无法确认顺序。")
    if training.get("note"):
        lines.append(f"- AI 训练备注：{training['note']}")
    lines.extend(["", "## 重复出现的问题"])
    weaknesses = report.get("weaknesses") or []
    if weaknesses:
        for item in weaknesses:
            lines.append(f"- **{item['title']}**：{item['text']}")
    else:
        lines.append("- 当前缓存数据不足以识别重复问题，未生成推断。")
    notices = report.get("notices") or []
    if notices:
        lines.extend(["", "## 数据说明"])
        lines.extend(f"- {notice}" for notice in notices)
    evidence = (report.get("evidence") or {}).get("sources") or {}
    if evidence:
        lines.extend(["", "## 证据来源", ""])
        for source, text in evidence.items():
            lines.append(f"- `{source}`：{text}")
    return "\n".join(lines) + "\n"


def weekly_report(settings, memory, user: str, limit: int = DEFAULT_LIMIT) -> dict:
    limit = max(1, min(int(limit), MAX_LIMIT))
    notices = []
    with timeline_cache.archive(settings.data_dir) as db:
        owner = next(iter(timeline_cache.owners_for_user(db, user)), None)
        entries = cached_history.summaries(db, owner, limit) if owner else []
        if not entries:
            try:
                with connect(settings.lockfile) as client:
                    account = client.account()
                    rows = client.history(limit, puuid=account)
                    owner = owner or user_key(f"{user}\0{account}")
                    timeline_cache.register_owner(db, owner, user)
                    timeline_cache.save_history(db, owner, rows)
                entries = cached_history.summaries(db, owner, limit)
            except ClientError:
                notices.append("尚未缓存近期对局，且当前无法连接国服客户端；未生成趋势与弱点分析。")
                entries = []
        records, verified, sources = [], [], {}
        for entry in reversed(entries):
            game_id = str(entry["game_id"])
            base = {
                "game_id": game_id, "started_at": entry.get("started_at"),
                "champion_id": entry.get("champion_id"), "win": entry.get("win"),
                "queue_id": entry.get("queue_id"), "position": entry.get("position"),
                "gold_delta": None, "cs_delta": None, "deaths": None, "source": None,
            }
            metadata, frames = cached_history.read(db, owner, game_id)
            if metadata is None:
                records.append({**base, "available": False, "reason": "尚未同步这局的时间线"})
                continue
            try:
                match = cached_history.build_match(metadata, frames)
            except ClientError as exc:
                records.append({**base, "available": False, "reason": str(exc)})
                continue
            frame = next((item for item in match.frames if item.minute == 10), None)
            if frame is None:
                records.append({**base, "available": False, "reason": "缺少 10 分钟快照"})
                continue
            gold_delta = (frame.player_gold - frame.opponent_gold
                          if frame.opponent_gold is not None else None)
            own_cs, opponent_cs = frame.total_cs, frame.opponent_total_cs
            cs_delta = (own_cs - opponent_cs
                        if own_cs is not None and opponent_cs is not None else None)
            deaths = death_count(frames, match.player_id) if match.player_id is not None else None
            source = f"{game_id}@10m"
            record = {
                **base, "available": True,
                "position": match.player_position or base.get("position"),
                "gold_delta": gold_delta, "cs_delta": cs_delta, "deaths": deaths,
                "source": source,
            }
            records.append(record)
            verified.append((record, match, frames))
            parts = [f"{game_id} 10 分钟累计金币 {frame.player_gold}"]
            if frame.opponent_gold is not None:
                parts.append(f"对位 {frame.opponent_gold}，经济差 {gold_delta:+d} 金币")
            if own_cs is not None:
                parts.append(f"补刀 {own_cs}")
            if opponent_cs is not None:
                parts.append(f"对位补刀 {opponent_cs}，补刀差 {cs_delta:+d}")
            sources[source] = "，".join(parts)
            if deaths is not None:
                sources[f"{game_id}@deaths"] = f"{game_id} 整局死亡 {deaths} 次"
        series = {key: [(record.get(key) if record["available"] else None) for record in records]
                  for key in ("gold_delta", "cs_delta", "deaths")}
        trends = {
            "series": series,
            "average": {key: _average(values) for key, values in series.items()},
            "trend": {key: _trend(values) for key, values in series.items()},
        }
        weaknesses, weakness_notices = _weaknesses(records, verified, sources)
        notices.extend(weakness_notices)
        if entries and len(verified) < 2:
            notices.append("可核对的 10 分钟快照少于 2 局，未识别重复问题。")
        owners = timeline_cache.owners_for_user(db, user)
        training = _training_section(db, user, memory, owners)
        samples = ([training["goal"]["baseline"]] if training.get("goal") else []) + training.get("matches", [])
        for sample in samples:
            if sample.get("source"):
                sources[sample["source"]] = _training_sample_text(sample)
    overview = {
        "games": len(records), "verified": len(verified), "pending": len(records) - len(verified),
        "wins": sum(1 for record in records if record.get("win") is True),
        "losses": sum(1 for record in records if record.get("win") is False),
    }
    report = {
        "available": bool(records),
        "limit": limit,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overview": overview,
        "matches": records,
        "trends": trends,
        "training": training,
        "weaknesses": weaknesses,
        "notices": notices,
        "evidence": {"sources": sources,
                     "game_ids": [record["game_id"] for record in records if record["available"]]},
    }
    report["markdown"] = render_markdown(report)
    return report
