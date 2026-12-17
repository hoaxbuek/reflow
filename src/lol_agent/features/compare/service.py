"""Multi-match comparison over cached history and timelines.

Compares 2-3 games for the current account without requiring a live League
Client when the timelines are already cached. Findings are deterministic and
always reference the original minute snapshot IDs.
"""
import re

from lol_agent.data_sources.cn import cached_history, timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.data_sources.cn.timeline import fetch_timeline
from lol_agent.features.training.models import death_count
from lol_agent.security.identity import user_key

KEY_MINUTES = (10, 15, 20)
MIN_MATCHES = 2
MAX_MATCHES = 3
_GAME_ID = re.compile(r"^[\w-]{1,80}$")


class CompareError(ValueError):
    pass


def parse_game_ids(raw) -> list[str]:
    parts = raw.split(",") if isinstance(raw, str) else list(raw)
    ids: list[str] = []
    for part in parts:
        value = str(part).strip()
        if not value:
            raise CompareError("对局编号不能为空。")
        if not _GAME_ID.fullmatch(value):
            raise CompareError("对局编号格式无效。")
        if value in ids:
            raise CompareError("对局编号不能重复。")
        ids.append(value)
    if not MIN_MATCHES <= len(ids) <= MAX_MATCHES:
        raise CompareError("请选择 2 到 3 场对局进行对比。")
    return ids


def _load(settings, user: str, game_ids: list[str]):
    with timeline_cache.archive(settings.data_dir) as db:
        owner = next(iter(timeline_cache.owners_for_user(db, user)), None)
        cached = {}
        missing = []
        for game_id in game_ids:
            metadata, frames = cached_history.read(db, owner, game_id) if owner else (None, None)
            if metadata is None:
                missing.append(game_id)
            else:
                cached[game_id] = (metadata, frames)
        if missing:
            try:
                with connect(settings.lockfile) as client:
                    account = client.account()
                    if owner is None:
                        owner = user_key(f"{user}\0{account}")
                    for game_id in missing:
                        metadata, frames = cached_history.read(db, owner, game_id)
                        if metadata is None:
                            metadata, frames = fetch_timeline(client, account, game_id)
                            timeline_cache.register_owner(db, owner, user)
                            timeline_cache.save_timeline(db, owner, metadata, frames)
                        cached[game_id] = (metadata, frames)
            except ClientError as exc:
                raise ClientError(
                    f"以下对局尚未缓存时间线：{'、'.join(missing)}。请先同步近期战绩或保持客户端在线后重试。"
                ) from exc
        history = {str(row["game_id"]): row for row in timeline_cache.read_history(db, owner)} if owner else {}
        return [(game_id, *cached[game_id], history.get(game_id, {})) for game_id in game_ids]


def _snapshot_text(game_id: str, sample: dict) -> str:
    parts = [f"{game_id} {sample['minute']} 分钟累计金币 {sample['player_gold']}"]
    if sample["opponent_gold"] is not None:
        parts.append(f"对位 {sample['opponent_gold']}，经济差 {sample['gold_delta']:+d} 金币")
    if sample["player_cs"] is not None:
        parts.append(f"补刀 {sample['player_cs']}")
    if sample["opponent_cs"] is not None:
        parts.append(f"对位补刀 {sample['opponent_cs']}，补刀差 {sample['cs_delta']:+d}")
    return "，".join(parts)


def _frame_sample(game_id: str, frame) -> dict:
    opponent_gold = frame.opponent_gold
    gold_delta = frame.player_gold - opponent_gold if opponent_gold is not None else None
    player_cs, opponent_cs = frame.total_cs, frame.opponent_total_cs
    cs_delta = player_cs - opponent_cs if player_cs is not None and opponent_cs is not None else None
    level_delta = (frame.level - frame.opponent_level
                   if frame.level is not None and frame.opponent_level is not None else None)
    sample = {
        "minute": frame.minute,
        "timestamp_ms": frame.timestamp_ms,
        "player_gold": frame.player_gold,
        "opponent_gold": opponent_gold,
        "gold_delta": gold_delta,
        "player_cs": player_cs,
        "opponent_cs": opponent_cs,
        "cs_delta": cs_delta,
        "level": frame.level,
        "opponent_level": frame.opponent_level,
        "level_delta": level_delta,
        "source": f"{game_id}@{frame.minute}m",
    }
    sample["text"] = _snapshot_text(game_id, sample)
    return sample


def _match_entry(game_id, metadata, frames, history_row, match, key_minutes, sources):
    frame_map = {frame.minute: frame for frame in match.frames}
    minutes = {}
    missing = []
    for minute in key_minutes:
        frame = frame_map.get(minute)
        if frame is None:
            missing.append(minute)
            continue
        sample = _frame_sample(game_id, frame)
        minutes[str(minute)] = sample
        sources[sample["source"]] = sample["text"]
    win = metadata.get("win")
    if not isinstance(win, bool):
        win = history_row.get("win") if isinstance(history_row.get("win"), bool) else None
    champion_id = match.player_champion_id or metadata.get("champion_id") or history_row.get("champion_id")
    position = match.player_position or metadata.get("position") or history_row.get("position")
    deaths = death_count(frames, match.player_id) if match.player_id is not None else None
    deaths_source = f"{game_id}@deaths" if deaths is not None else None
    if deaths is not None:
        sources[deaths_source] = f"{game_id} 整局死亡 {deaths} 次"
    lane = None
    for minute in key_minutes:
        sample = minutes.get(str(minute))
        if sample:
            lane = {"minute": minute, "cs": sample["player_cs"], "opponent_cs": sample["opponent_cs"],
                    "cs_delta": sample["cs_delta"], "gold": sample["player_gold"],
                    "opponent_gold": sample["opponent_gold"], "gold_delta": sample["gold_delta"],
                    "source": sample["source"]}
            break
    return {
        "game_id": game_id,
        "started_at": metadata.get("started_at") or history_row.get("started_at"),
        "queue_id": (metadata.get("queue_id") if metadata.get("queue_id") is not None
                     else history_row.get("queue_id")),
        "patch": match.patch,
        "champion_id": champion_id,
        "opponent_champion_id": match.opponent_champion_id,
        "position": position,
        "opponent_position": match.opponent_position,
        "win": win,
        "result": "胜利" if win is True else "失败" if win is False else "未知",
        "deaths": deaths,
        "deaths_source": deaths_source,
        "minutes": minutes,
        "missing_minutes": missing,
        "lane": lane,
        "sources": [*(sample["source"] for sample in minutes.values()),
                    *([deaths_source] if deaths_source else [])],
    }


def _common_minutes(entries, key_minutes, metric):
    return [minute for minute in key_minutes
            if all(entry["minutes"].get(str(minute), {}).get(metric) is not None for entry in entries)]


def _finding(kind, metric, minute, text, sources, game_ids, values=None):
    finding = {"id": f"finding:{kind}" + (f"-{minute}m" if minute is not None else ""),
               "kind": kind, "metric": metric, "minute": minute, "text": text,
               "game_ids": game_ids, "sources": sources}
    if values is not None:
        finding["values"] = values
    return finding


def _build_findings(entries, key_minutes):
    findings = []
    if len(entries) < MIN_MATCHES:
        return findings
    all_ids = [entry["game_id"] for entry in entries]
    for metric, label, unit in (("gold_delta", "对位经济差", "金币"), ("cs_delta", "补刀差", "刀")):
        common = _common_minutes(entries, key_minutes, metric)
        if not common:
            continue
        first = common[0]
        first_samples = [entry["minutes"][str(first)] for entry in entries]
        first_values = [sample[metric] for sample in first_samples]
        first_sources = [sample["source"] for sample in first_samples]
        detail = "、".join(f"{entry['game_id']} {value:+d} {unit} [{sample['source']}]"
                           for entry, value, sample in zip(entries, first_values, first_samples))
        if all(value < 0 for value in first_values):
            findings.append(_finding(
                f"{metric}_deficit", metric, first,
                f"{first} 分钟{label}在所有 {len(entries)} 局都落后：{detail}。",
                first_sources, all_ids, first_values))
        elif all(value > 0 for value in first_values):
            findings.append(_finding(
                f"{metric}_lead", metric, first,
                f"{first} 分钟{label}在所有 {len(entries)} 局都领先：{detail}。",
                first_sources, all_ids, first_values))
        if len(common) < 2:
            continue
        last = common[-1]
        last_samples = [entry["minutes"][str(last)] for entry in entries]
        last_values = [sample[metric] for sample in last_samples]
        if all(value < 0 for value in first_values) and all(value > 0 for value in last_values):
            direction = "从全部落后转为全部领先"
        elif all(value > 0 for value in first_values) and all(value < 0 for value in last_values):
            direction = "从全部领先转为全部落后"
        else:
            direction = None
        if direction:
            last_detail = "、".join(f"{entry['game_id']} {value:+d} {unit} [{sample['source']}]"
                                    for entry, value, sample in zip(entries, last_values, last_samples))
            findings.append(_finding(
                f"{metric}_trend", metric, last,
                f"{label}{direction}：{first} 分钟与 {last} 分钟对比，{last} 分钟 {last_detail}。",
                [*first_sources, *(sample["source"] for sample in last_samples)],
                all_ids, {"first": first_values, "last": last_values}))
    if all(entry["deaths"] is not None for entry in entries):
        values = [entry["deaths"] for entry in entries]
        death_sources = [entry["deaths_source"] for entry in entries]
        detail = "、".join(f"{entry['game_id']} {value} 次 [{entry['deaths_source']}]"
                           for entry, value in zip(entries, values))
        if min(values) >= 5:
            findings.append(_finding(
                "deaths_high", "deaths", None,
                f"每局死亡次数都偏高（不少于 5 次）：{detail}。", death_sources, all_ids, values))
        elif max(values) - min(values) >= 3:
            findings.append(_finding(
                "deaths_variance", "deaths", None,
                f"各局死亡数差异明显（最高 {max(values)} 次、最低 {min(values)} 次，"
                f"相差 {max(values) - min(values)} 次）：{detail}。",
                death_sources, all_ids, values))
    for metric, label, unit, threshold in (("gold_delta", "对位经济差", "金币", 200),
                                           ("cs_delta", "补刀差", "刀", 8)):
        common = _common_minutes(entries, key_minutes, metric)
        if not common:
            continue
        minute = common[0]
        pairs = [(entry, entry["minutes"][str(minute)][metric]) for entry in entries]
        best = max(pairs, key=lambda item: item[1])
        worst = min(pairs, key=lambda item: item[1])
        spread = best[1] - worst[1]
        if spread < threshold:
            continue
        best_source = best[0]["minutes"][str(minute)]["source"]
        worst_source = worst[0]["minutes"][str(minute)]["source"]
        findings.append(_finding(
            f"{metric}_gap", metric, minute,
            f"{minute} 分钟{label}差异最大：{best[0]['game_id']} {best[1]:+d} {unit} [{best_source}]，"
            f"{worst[0]['game_id']} {worst[1]:+d} {unit} [{worst_source}]，相差 {spread} {unit}。",
            [best_source, worst_source], [best[0]["game_id"], worst[0]["game_id"]],
            {"best": best[1], "worst": worst[1], "spread": spread}))
        break
    return findings


def _pairwise_deltas(entries, key_minutes):
    base = entries[0]
    deltas = []
    for entry in entries[1:]:
        minutes = {}
        for minute in key_minutes:
            left = base["minutes"].get(str(minute))
            right = entry["minutes"].get(str(minute))
            if not left or not right:
                continue
            delta = {}
            for key in ("gold_delta", "cs_delta", "level_delta"):
                delta[key] = (right[key] - left[key]
                              if left.get(key) is not None and right.get(key) is not None else None)
            minutes[str(minute)] = delta
        deltas.append({
            "game_id": entry["game_id"],
            "against": base["game_id"],
            "deaths": (entry["deaths"] - base["deaths"]
                       if entry["deaths"] is not None and base["deaths"] is not None else None),
            "minutes": minutes,
        })
    return deltas


def compare_matches(settings, user: str, game_ids) -> dict:
    ids = parse_game_ids(game_ids)
    loaded = _load(settings, user, ids)
    built = []
    for game_id, metadata, frames, history_row in loaded:
        try:
            match = cached_history.build_match(metadata, frames)
        except ClientError as exc:
            raise ClientError(f"对局 {game_id} 无法用于对比：{exc}") from exc
        built.append((game_id, metadata, frames, history_row, match))
    frame_minutes = sorted({frame.minute for *_, match in built for frame in match.frames})
    key_minutes = [minute for minute in KEY_MINUTES if minute in frame_minutes]
    if not key_minutes:
        if not frame_minutes:
            raise CompareError("所选对局没有可用的分钟快照，无法对比。")
        key_minutes = sorted({frame_minutes[0], frame_minutes[len(frame_minutes) // 2], frame_minutes[-1]})
    sources = {}
    entries = [_match_entry(game_id, metadata, frames, history_row, match, key_minutes, sources)
               for game_id, metadata, frames, history_row, match in built]
    findings = _build_findings(entries, key_minutes)
    context = {
        "same_champion": (len({entry["champion_id"] for entry in entries}) == 1
                          and entries[0]["champion_id"] is not None),
        "same_position": (len({entry["position"] for entry in entries}) == 1
                          and entries[0]["position"] is not None),
        "champion_ids": [entry["champion_id"] for entry in entries],
        "positions": [entry["position"] for entry in entries],
    }
    return {
        "count": len(entries),
        "game_ids": ids,
        "key_minutes": key_minutes,
        "matches": entries,
        "deltas": _pairwise_deltas(entries, key_minutes),
        "findings": findings,
        "context": context,
        "sources": sources,
        "text": ("\n".join(f"- {finding['text']}" for finding in findings)
                 if findings else "未发现所有对局都一致的重复差异，请结合上表逐项比较。"),
    }
