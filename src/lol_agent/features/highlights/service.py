"""Deterministic highlight windows and recap card data from cached timelines.

Everything here is derived from cached minute frames, gold points and recorded
key events. Reasons only restate observed values and events; no causal claims
are invented. No replay or video is attached or fabricated: payloads and the
PNG card explicitly mark that only window metadata is available.
"""
from collections import Counter
from datetime import datetime, timezone

from lol_agent.data_sources.cn import cached_history, timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.data_sources.cn.timeline import fetch_timeline
from lol_agent.domain.review import GameEvent, Match
from lol_agent.domain.swings import analyze, clock, participant_label
from lol_agent.security.identity import user_key
from lol_agent.features.highlights.card import RecapCardUnavailable, render_recap_png

DEFAULT_HIGHLIGHT_LIMIT = 5
MAX_HIGHLIGHT_LIMIT = 10
DEFAULT_RECAP_LIMIT = 3
EVENT_WINDOW_PAD_MS = 5_000
EVENT_CLUSTER_GAP_MS = 45_000
EVENT_CLUSTER_SPAN_MS = 90_000

EVENT_KIND_LABELS = {
    "CHAMPION_KILL": "英雄击杀",
    "BUILDING_KILL": "建筑摧毁",
    "ELITE_MONSTER_KILL": "大型野怪击杀",
}
MEDIA_POLICY = {
    "video_available": False,
    "replay_file_available": False,
    "kind": "metadata_only",
    "note": ("未提供或生成回放视频；精彩时间窗仅包含缓存时间线、关键事件与经济波动的元数据，"
             "可用于在客户端回放中定位。"),
    "note_en": "Metadata only - no replay video is attached or fabricated.",
}
LIMITATIONS = [
    "仅基于缓存时间线、经济差与事件记录整理时间窗，不推断未记录的原因、操作意图或未发生的事件。",
    "事件时间窗为事件前后约 5 秒的定位范围，经济时间窗为相邻快照区间；没有绑定回放视频。",
]


class RecapCardError(RecapCardUnavailable):
    """Raised when the PNG card cannot be rendered in this environment."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp_limit(limit: int | None, default: int, maximum: int) -> int:
    try:
        value = int(limit) if limit is not None else default
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, maximum))


def _event_entries(game_id: str, match: Match) -> list[dict]:
    ordered = sorted(
        enumerate(match.key_events),
        key=lambda item: (
            item[1].timestamp_ms,
            item[1].kind,
            item[1].killer_id or 0,
            item[1].victim_id or 0,
            item[0],
        ),
    )
    entries = []
    for index, (_, event) in enumerate(ordered, 1):
        source = f"{game_id}@event-{index}"
        entries.append({"event": event, "source": source, "text": event_text(match, event)})
    return entries


def event_text(match: Match, event: GameEvent) -> str:
    """Deterministic Chinese event summary that only restates recorded fields."""
    time = clock(event.timestamp_ms)
    killer = participant_label(match, event.killer_id)
    victim = participant_label(match, event.victim_id)
    assists = "、".join(participant_label(match, participant_id) for participant_id in event.assisting_ids)
    position = "位置未知"
    if event.position and {"x", "y"} <= event.position.keys():
        position = f"({event.position['x']},{event.position['y']})"
    assist_text = f"，助攻 {assists}" if assists else ""
    if event.kind == "CHAMPION_KILL":
        return f"{time} {killer} 击杀 {victim}{assist_text}，位置 {position}"
    if event.kind == "BUILDING_KILL":
        lane = f"，路线 {event.lane_type}" if event.lane_type else ""
        return f"{time} {killer} 摧毁 {event.target or '建筑'}{lane}{assist_text}，位置 {position}"
    if event.kind == "ELITE_MONSTER_KILL":
        return f"{time} {killer} 击杀 {event.target or '大型野怪'}{assist_text}，位置 {position}"
    return f"{time} {event.kind}，位置 {position}"


def _event_payload(entry: dict) -> dict:
    event = entry["event"]
    return {
        "timestamp_ms": event.timestamp_ms,
        "kind": event.kind,
        "killer_id": event.killer_id,
        "victim_id": event.victim_id,
        "assisting_ids": list(event.assisting_ids),
        "target": event.target,
        "lane_type": event.lane_type,
        "position": event.position,
        "source": entry["source"],
        "text": entry["text"],
    }


def _event_is_player_involved(event: GameEvent, player_id: int | None) -> bool:
    if player_id is None:
        return False
    return player_id == event.killer_id or player_id == event.victim_id or player_id in event.assisting_ids


def _event_anchor_ms(events: list[GameEvent]) -> int:
    priority = {"CHAMPION_KILL": 0, "ELITE_MONSTER_KILL": 1, "BUILDING_KILL": 2}
    anchor = min(events, key=lambda event: (priority.get(event.kind, 3), event.timestamp_ms))
    return anchor.timestamp_ms


def _nearest_frame_minute(match: Match, timestamp_ms: int) -> int | None:
    if not match.frames:
        return None

    def stamp(frame):
        return frame.timestamp_ms if isinstance(frame.timestamp_ms, int) else frame.minute * 60000

    best = min(match.frames, key=lambda frame: (abs(stamp(frame) - timestamp_ms), frame.minute))
    return best.minute if abs(stamp(best) - timestamp_ms) <= 65_000 else None


def _frame_source_text(match: Match, minute: int) -> str | None:
    frame = next((item for item in match.frames if item.minute == minute), None)
    if frame is None:
        return None
    parts = [f"{match.match_id} 第 {minute} 分钟快照：累计金币 {frame.player_gold}"]
    if frame.opponent_gold is not None:
        parts.append(f"对位 {frame.opponent_gold}，经济差 {frame.player_gold - frame.opponent_gold:+d} 金币")
    cs = frame.total_cs
    if cs is not None:
        parts.append(f"补刀 {cs}")
    if frame.opponent_total_cs is not None:
        parts.append(f"对位补刀 {frame.opponent_total_cs}")
    return "，".join(parts)


def _gold_windows(match: Match, entries: list[dict], sources: dict) -> list[dict]:
    result = analyze(match, "auto")
    if "error" in result:
        return []
    scope = result.get("scope", "auto")
    scope_label = "全队" if scope == "team" else "对位"
    source_id = f"{match.match_id}@gold-timeline"
    sources[source_id] = f"{match.match_id} {scope_label}逐分钟经济差序列"
    frame_minutes = {frame.minute for frame in match.frames}

    def details_between(start_ms: int, end_ms: int) -> list[dict]:
        return [_event_payload(entry) for entry in entries
                if start_ms < entry["event"].timestamp_ms <= end_ms]

    windows = []
    crossing_ranges = set()
    for crossing in result.get("crossings", []):
        start, end = crossing["start_ms"], crossing["end_ms"]
        before, after = crossing["before"], crossing["after"]
        change = after - before
        crossing_ranges.add((start, end))
        direction = "我方反超" if after > 0 else "敌方反超"
        details = details_between(start, end)
        counts = Counter(detail["kind"] for detail in details)
        summary = "、".join(f"{EVENT_KIND_LABELS.get(kind, kind)} {count} 次"
                           for kind, count in counts.items())
        reason = (f"{scope_label}经济差在 {clock(start)}–{clock(end)} 由 {before:+d} 变为 {after:+d} 金币"
                  f"（变化 {change:+d}），{direction}")
        reason += f"；同期记录到{summary}。" if summary else "。"
        evidence = [source_id]
        for minute in sorted({int(round(start / 60000)), int(round(end / 60000))}):
            if minute in frame_minutes:
                snapshot = f"{match.match_id}@{minute}m"
                evidence.append(snapshot)
                text = _frame_source_text(match, minute)
                if text:
                    sources.setdefault(snapshot, text)
        evidence.extend(detail["source"] for detail in details)
        for detail in details:
            sources.setdefault(detail["source"], detail["text"])
        windows.append({
            "id": f"hl:gold-crossing:{start}-{end}",
            "kind": "gold_crossing",
            "title": f"{clock(start)}–{clock(end)} {direction}",
            "reason": reason,
            "start_ms": start,
            "end_ms": end,
            "start_label": clock(start),
            "end_label": clock(end),
            "anchor_ms": end,
            "player_involved": any(
                _event_is_player_involved(entry["event"], match.player_id)
                for entry in entries if start < entry["event"].timestamp_ms <= end),
            "evidence": list(dict.fromkeys(evidence)),
            "events": details,
            "gold": {"scope": scope, "before": before, "after": after, "change": change},
            "_score": 62 + min(38, abs(change) // 50) + (8 if details else 0),
        })

    largest = result.get("largest") or {}
    if {"start_ms", "end_ms", "before", "after"} <= largest.keys():
        start, end = largest["start_ms"], largest["end_ms"]
        before, after = largest["before"], largest["after"]
        change = after - before
        if change and (start, end) not in crossing_ranges:
            details = details_between(start, end)
            reason = (f"相邻快照中{scope_label}经济差变化最大：{clock(start)}–{clock(end)} "
                      f"{before:+d} → {after:+d} 金币（变化 {change:+d}）")
            if details:
                reason += "；同期记录到" + "、".join(
                    f"{EVENT_KIND_LABELS.get(kind, kind)} {count} 次"
                    for kind, count in Counter(detail["kind"] for detail in details).items())
            reason += "。"
            evidence = [source_id]
            for minute in sorted({int(round(start / 60000)), int(round(end / 60000))}):
                if minute in frame_minutes:
                    snapshot = f"{match.match_id}@{minute}m"
                    evidence.append(snapshot)
                    text = _frame_source_text(match, minute)
                    if text:
                        sources.setdefault(snapshot, text)
            evidence.extend(detail["source"] for detail in details)
            for detail in details:
                sources.setdefault(detail["source"], detail["text"])
            windows.append({
                "id": f"hl:gold-swing:{start}-{end}",
                "kind": "gold_swing",
                "title": f"{clock(start)}–{clock(end)} 最大经济波动",
                "reason": reason,
                "start_ms": start,
                "end_ms": end,
                "start_label": clock(start),
                "end_label": clock(end),
                "anchor_ms": start,
                "player_involved": any(
                    _event_is_player_involved(entry["event"], match.player_id)
                    for entry in entries if start < entry["event"].timestamp_ms <= end),
                "evidence": list(dict.fromkeys(evidence)),
                "events": details,
                "gold": {"scope": scope, "before": before, "after": after, "change": change},
                "_score": 55 + min(38, abs(change) // 50) + (8 if details else 0),
            })
    return windows


def _clusters(entries: list[dict]) -> list[list[dict]]:
    clusters: list[list[dict]] = []
    current: list[dict] = []
    for entry in entries:
        timestamp = entry["event"].timestamp_ms
        if current:
            previous = current[-1]["event"].timestamp_ms
            span = timestamp - current[0]["event"].timestamp_ms
            if timestamp - previous > EVENT_CLUSTER_GAP_MS or span > EVENT_CLUSTER_SPAN_MS:
                clusters.append(current)
                current = []
        current.append(entry)
    if current:
        clusters.append(current)
    return clusters


def _event_windows(match: Match, entries: list[dict], sources: dict) -> list[dict]:
    windows = []
    for cluster in _clusters(entries):
        events = [entry["event"] for entry in cluster]
        first_ts, last_ts = events[0].timestamp_ms, events[-1].timestamp_ms
        start = max(0, first_ts - EVENT_WINDOW_PAD_MS)
        end = last_ts + EVENT_WINDOW_PAD_MS
        counts = Counter(event.kind for event in events)
        player_id = match.player_id
        player_involved = any(_event_is_player_involved(event, player_id) for event in events)
        if "ELITE_MONSTER_KILL" in counts:
            kind = "objective"
            target = next((event.target for event in events
                           if event.kind == "ELITE_MONSTER_KILL" and event.target), None)
            title = f"大型资源 · {target}" if target else "大型资源"
        elif counts.get("CHAMPION_KILL", 0) >= 2:
            kind = "skirmish"
            title = f"多人击杀 · {counts['CHAMPION_KILL']} 次"
        elif "BUILDING_KILL" in counts:
            kind = "building"
            targets = list(dict.fromkeys(
                event.target for event in events if event.kind == "BUILDING_KILL" and event.target))
            title = f"建筑摧毁 · {'、'.join(targets)}" if targets else "建筑摧毁"
        elif counts.get("CHAMPION_KILL", 0) == 1:
            kill = next(event for event in events if event.kind == "CHAMPION_KILL")
            if player_id is not None and kill.killer_id == player_id:
                kind, title = "kill", "玩家击杀"
            elif player_id is not None and kill.victim_id == player_id:
                kind, title = "death", "玩家阵亡"
            else:
                kind, title = "kill", "英雄击杀"
        else:
            kind, title = "event", "关键事件"
        reason = f"记录到 {len(cluster)} 个关键事件：" + "；".join(entry["text"] for entry in cluster) + "。"
        evidence = [entry["source"] for entry in cluster]
        for entry in cluster:
            sources.setdefault(entry["source"], entry["text"])
        minute = _nearest_frame_minute(match, first_ts)
        if minute is not None:
            snapshot = f"{match.match_id}@{minute}m"
            text = _frame_source_text(match, minute)
            if text:
                evidence.append(snapshot)
                sources.setdefault(snapshot, text)
        if kind == "objective":
            score = 78 + 4 * len(cluster) + (6 if player_involved else 0)
        elif kind == "skirmish":
            score = 68 + 7 * counts["CHAMPION_KILL"] + (6 if player_involved else 0)
        elif kind == "building":
            score = 58 + 3 * len(cluster) + (4 if player_involved else 0)
        elif kind in {"kill", "death"}:
            score = 52 + (6 if player_involved else 0)
        else:
            score = 40
        windows.append({
            "id": f"hl:events:{start}-{end}",
            "kind": kind,
            "title": title,
            "reason": reason,
            "start_ms": start,
            "end_ms": end,
            "start_label": clock(start),
            "end_label": clock(end),
            "anchor_ms": _event_anchor_ms(events),
            "player_involved": player_involved,
            "evidence": list(dict.fromkeys(evidence)),
            "events": [_event_payload(entry) for entry in cluster],
            "event_counts": dict(counts),
            "_score": score,
        })
    return windows


def _match_header(match: Match, metadata: dict | None = None, history_row: dict | None = None) -> dict:
    metadata = metadata or {}
    history_row = history_row or {}
    win = metadata.get("win") if isinstance(metadata.get("win"), bool) else None
    if win is None and isinstance(history_row.get("win"), bool):
        win = history_row["win"]
    champion_id = match.player_champion_id or metadata.get("champion_id") or history_row.get("champion_id")
    queue_id = metadata.get("queue_id") if metadata.get("queue_id") is not None else history_row.get("queue_id")
    return {
        "game_id": match.match_id,
        "match_id": match.match_id,
        "result": "胜利" if win is True else "失败" if win is False else "结果未知",
        "win": win,
        "champion_id": champion_id,
        "opponent_champion_id": match.opponent_champion_id,
        "champion": {"id": champion_id, "label": f"英雄 {champion_id}" if champion_id else "未确认英雄"},
        "opponent": {"id": match.opponent_champion_id,
                     "label": f"英雄 {match.opponent_champion_id}" if match.opponent_champion_id else "未确认对位"},
        "position": match.player_position or metadata.get("position"),
        "opponent_position": match.opponent_position,
        "queue_id": queue_id,
        "patch": match.patch,
        "server": match.server,
        "started_at": metadata.get("started_at") or history_row.get("started_at"),
    }


def extract_highlights(match: Match, *, metadata: dict | None = None, history_row: dict | None = None,
                       limit: int = DEFAULT_HIGHLIGHT_LIMIT) -> dict:
    """Return deterministic highlight windows with reasons and evidence IDs."""
    game_id = match.match_id
    limit = _clamp_limit(limit, DEFAULT_HIGHLIGHT_LIMIT, MAX_HIGHLIGHT_LIMIT)
    entries = _event_entries(game_id, match)
    sources: dict[str, str] = {}
    candidates = _gold_windows(match, entries, sources) + _event_windows(match, entries, sources)
    unique: dict[str, dict] = {}
    for window in candidates:
        unique.setdefault(window["id"], window)
    ordered = sorted(unique.values(), key=lambda item: (-item["_score"], item["start_ms"], item["id"]))
    selected = []
    for rank, window in enumerate(ordered[:limit], 1):
        clean = {key: value for key, value in window.items() if not key.startswith("_")}
        clean["rank"] = rank
        selected.append(clean)
    evidence_ids: list[str] = []
    for window in selected:
        for source in window.get("evidence", []):
            if source not in evidence_ids:
                evidence_ids.append(source)
    header = _match_header(match, metadata, history_row)
    total = len(ordered)
    if not selected:
        limitations = [*LIMITATIONS, "缓存时间线没有可提取的关键事件或经济波动，未生成推测性的精彩时间窗。"]
    else:
        limitations = list(LIMITATIONS)
    return {
        **header,
        "available": True,
        "count": len(selected),
        "total_candidates": total,
        "limit": limit,
        "windows": selected,
        "evidence_ids": evidence_ids,
        "sources": {source: sources[source] for source in evidence_ids if source in sources},
        "media": dict(MEDIA_POLICY),
        "limitations": limitations,
        "data_policy": "deterministic_cache_only",
        "generated_at": _now_iso(),
    }


def _duration_ms(match: Match) -> int:
    stamps = []
    for frame in match.frames:
        stamps.append(frame.timestamp_ms if isinstance(frame.timestamp_ms, int) else frame.minute * 60000)
    stamps.extend(point.timestamp_ms for point in match.gold_points)
    stamps.extend(event.timestamp_ms for event in match.key_events)
    return max(stamps) if stamps else 0


def _kda(match: Match, history_row: dict, sources: dict, game_id: str) -> dict:
    def from_history(key):
        value = history_row.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    kills, deaths, assists = from_history("kills"), from_history("deaths"), from_history("assists")
    origin = "history"
    if kills is None or deaths is None or assists is None:
        kills_from_events = sum(1 for event in match.key_events
                                if event.kind == "CHAMPION_KILL" and match.player_id is not None
                                and event.killer_id == match.player_id)
        deaths_from_events = sum(1 for event in match.key_events
                                 if event.kind == "CHAMPION_KILL" and match.player_id is not None
                                 and event.victim_id == match.player_id)
        assists_from_events = sum(1 for event in match.key_events
                                  if event.kind == "CHAMPION_KILL" and match.player_id is not None
                                  and match.player_id in event.assisting_ids)
        if match.key_events:
            origin = "events"
            kills = kills if kills is not None else kills_from_events
            deaths = deaths if deaths is not None else deaths_from_events
            assists = assists if assists is not None else assists_from_events
    if origin == "history" and any(value is not None for value in (kills, deaths, assists)):
        sources[f"{game_id}@summary"] = (f"{game_id} 战绩摘要：击杀 {kills if kills is not None else '—'} / "
                                         f"阵亡 {deaths if deaths is not None else '—'} / "
                                         f"助攻 {assists if assists is not None else '—'}")
    ratio = None
    if None not in (kills, deaths, assists):
        ratio = round((kills + assists) / max(1, deaths), 2)
    return {"kills": kills, "deaths": deaths, "assists": assists, "ratio": ratio,
            "source": f"{game_id}@summary" if origin == "history" and
            any(value is not None for value in (kills, deaths, assists)) else None}


def _cs(match: Match) -> int | None:
    for frame in reversed(match.frames):
        total = frame.total_cs
        if total is not None:
            return total
    performance = match.player_performance
    if performance is None:
        return None
    if performance.minions_killed is None and performance.jungle_minions_killed is None:
        return None
    return (performance.minions_killed or 0) + (performance.jungle_minions_killed or 0)


def build_recap_payload(match: Match, *, game_id: str | None = None, metadata: dict | None = None,
                        frames: list[dict] | None = None, history_row: dict | None = None,
                        limit: int = DEFAULT_RECAP_LIMIT) -> dict:
    """Summarize result, champions, key metrics, top highlights and evidence IDs."""
    limit = _clamp_limit(limit, DEFAULT_RECAP_LIMIT, MAX_HIGHLIGHT_LIMIT)
    game_id = str(game_id or match.match_id)
    metadata = metadata or {}
    history_row = history_row or {}
    highlights = extract_highlights(match, metadata=metadata, history_row=history_row, limit=limit)
    header = _match_header(match, metadata, history_row)
    sources: dict[str, str] = {}
    evidence_ids: list[str] = []

    def register(source: str | None, text: str | None = None):
        if not source:
            return
        if text:
            sources.setdefault(source, text)
        if source not in evidence_ids:
            evidence_ids.append(source)

    # Sources carried over from the selected highlight windows.
    for source, text in highlights["sources"].items():
        sources.setdefault(source, text)
    for source in highlights["evidence_ids"]:
        register(source)

    kda = _kda(match, history_row, sources, game_id)
    register(kda["source"])
    deaths = kda["deaths"]
    if deaths is None and match.player_id is not None and match.key_events:
        deaths = sum(1 for event in match.key_events
                     if event.kind == "CHAMPION_KILL" and event.victim_id == match.player_id)
    deaths_source = f"{game_id}@deaths" if deaths is not None else None
    if deaths_source:
        register(deaths_source, f"{game_id} 整局死亡 {deaths} 次")

    cs = _cs(match)
    metrics: list[dict] = []
    if kda["kills"] is not None or kda["assists"] is not None or kda["deaths"] is not None:
        parts = [str(value) if value is not None else "—"
                 for value in (kda["kills"], kda["deaths"], kda["assists"])]
        metrics.append({
            "key": "kda", "label": "K / D / A", "value": " / ".join(parts),
            "text": " / ".join(parts),
            "note": f"KDA {kda['ratio']:.2f}" if kda["ratio"] is not None else "",
            "sources": [kda["source"]] if kda["source"] else [],
        })
    if cs is not None:
        metrics.append({"key": "cs", "label": "补刀", "value": cs, "text": str(cs),
                        "unit": "", "sources": []})
    if deaths is not None:
        metrics.append({"key": "deaths", "label": "整局死亡", "value": deaths, "unit": "次",
                        "text": f"{deaths} 次", "sources": [deaths_source] if deaths_source else []})
    key_minutes = []
    if match.frames:
        available = {frame.minute for frame in match.frames}
        key_minutes = [minute for minute in (10, 15, 20) if minute in available]
        if not key_minutes:
            key_minutes = sorted(available)[:3]
    for minute in key_minutes:
        frame = next(item for item in match.frames if item.minute == minute)
        snapshot = f"{game_id}@{minute}m"
        source_text = _frame_source_text(match, minute)
        if source_text:
            register(snapshot, source_text)
        if frame.opponent_gold is not None:
            delta = frame.player_gold - frame.opponent_gold
            metrics.append({
                "key": f"gold_delta_{minute}", "label": f"{minute} 分钟对位经济差",
                "value": delta, "unit": "金币", "text": f"{delta:+d}",
                "sources": [snapshot],
            })
        own_cs, opponent_cs = frame.total_cs, frame.opponent_total_cs
        if own_cs is not None and opponent_cs is not None:
            delta = own_cs - opponent_cs
            metrics.append({
                "key": f"cs_delta_{minute}", "label": f"{minute} 分钟补刀差",
                "value": delta, "unit": "刀", "text": f"{delta:+d}",
                "sources": [snapshot],
            })
    performance = match.player_performance
    if performance is not None:
        for key, label, unit in (("gold_earned", "本局经济", "金币"),
                                 ("damage_to_champions", "英雄伤害", ""),
                                 ("vision_score", "视野得分", "")):
            value = getattr(performance, key)
            if value is not None:
                metrics.append({"key": key, "label": label, "value": value, "unit": unit,
                                "text": f"{value}{(' ' + unit) if unit else ''}", "sources": []})

    duration_ms = _duration_ms(match)
    top_highlights = highlights["windows"]
    # Keep metric sources in the evidence list (highlight sources were added above).
    for metric in metrics:
        for source in metric.get("sources", []):
            register(source)
    ordered_sources = {source: sources[source] for source in evidence_ids if source in sources}
    return {
        **header,
        "game_id": game_id,
        "generated_at": _now_iso(),
        "duration_ms": duration_ms,
        "duration_label": clock(duration_ms),
        "kda": {"kills": kda["kills"], "deaths": deaths, "assists": kda["assists"],
                "ratio": kda["ratio"]},
        "cs": cs,
        "metrics": metrics,
        "top_highlights": top_highlights,
        "highlight_count": highlights["count"],
        "highlight_candidates": highlights["total_candidates"],
        "evidence_ids": evidence_ids,
        "sources": ordered_sources,
        "media": dict(MEDIA_POLICY),
        "limitations": list(highlights["limitations"]),
        "data_policy": "deterministic_cache_only",
    }


def load_game(settings, user: str, game_id: str, *, connect_fn=None):
    """Cache-first load of (metadata, frames, history_row, match)."""
    connect_fn = connect_fn or connect
    game_id = str(game_id)
    with timeline_cache.archive(settings.data_dir) as db:
        owner = next(iter(timeline_cache.owners_for_user(db, user)), None)
        metadata, frames = cached_history.read(db, owner, game_id) if owner else (None, None)
        if metadata is None:
            try:
                with connect_fn(settings.lockfile) as client:
                    account = client.account()
                    if owner is None:
                        owner = user_key(f"{user}\0{account}")
                    metadata, frames = cached_history.read(db, owner, game_id)
                    if metadata is None:
                        metadata, frames = fetch_timeline(client, account, game_id)
                        timeline_cache.register_owner(db, owner, user)
                        timeline_cache.save_timeline(db, owner, metadata, frames)
            except (ClientError, OSError) as exc:
                raise ClientError(
                    f"对局 {game_id} 尚未缓存时间线，请先同步近期战绩或保持客户端在线后重试。"
                ) from exc
        if metadata is None or frames is None:
            raise ClientError(
                f"对局 {game_id} 尚未缓存时间线，请先同步近期战绩或保持客户端在线后重试。")
        history_row = {}
        if owner:
            history = {str(row["game_id"]): row for row in timeline_cache.read_history(db, owner)
                       if isinstance(row, dict) and row.get("game_id") is not None}
            history_row = history.get(game_id, {})
    try:
        match = cached_history.build_match(metadata, frames)
    except ClientError as exc:
        raise ClientError(f"对局 {game_id} 无法整理时间线：{exc}") from exc
    return metadata, frames, history_row, match


def highlights_for(settings, user: str, game_id: str,
                   limit: int = DEFAULT_HIGHLIGHT_LIMIT) -> dict:
    metadata, frames, history_row, match = load_game(settings, user, game_id)
    return extract_highlights(match, metadata=metadata, history_row=history_row, limit=limit)


def recap_for(settings, user: str, game_id: str,
              limit: int = DEFAULT_RECAP_LIMIT) -> dict:
    metadata, frames, history_row, match = load_game(settings, user, game_id)
    return build_recap_payload(match, game_id=str(game_id), metadata=metadata, frames=frames,
                               history_row=history_row, limit=limit)


def load_game_for_share(settings, payload: dict):
    """Load a shared game from its cached owner namespace; no live client needed."""
    game_id = str(payload["game_id"])
    owner = payload.get("owner")
    if owner:
        with timeline_cache.archive(settings.data_dir) as db:
            cached = timeline_cache.read_timeline(db, owner, game_id)
            history_row = next(
                (row for row in timeline_cache.read_history(db, owner)
                 if isinstance(row, dict) and str(row.get("game_id")) == game_id), {})
        if not cached:
            raise ClientError("分享的对局缓存不存在或已超过保留期限，请让分享者重新生成链接。")
        metadata, frames = cached
        try:
            match = cached_history.build_match(metadata, frames)
        except ClientError as exc:
            raise ClientError(f"分享的对局无法整理时间线：{exc}") from exc
        return metadata, frames, history_row, match
    from lol_agent.data_sources.cn.timeline import load_review_match
    match = load_review_match(settings, payload["sub"], lockfile=settings.lockfile, game_id=game_id)
    return {}, [], {}, match


def highlights_for_share(settings, payload: dict,
                         limit: int = DEFAULT_HIGHLIGHT_LIMIT) -> dict:
    metadata, frames, history_row, match = load_game_for_share(settings, payload)
    return extract_highlights(match, metadata=metadata, history_row=history_row, limit=limit)


def recap_for_share(settings, payload: dict, limit: int = DEFAULT_RECAP_LIMIT) -> dict:
    metadata, frames, history_row, match = load_game_for_share(settings, payload)
    return build_recap_payload(match, game_id=str(payload["game_id"]), metadata=metadata,
                               frames=frames, history_row=history_row, limit=limit)


def render_card_png(payload: dict) -> bytes:
    try:
        return render_recap_png(payload)
    except RecapCardUnavailable:
        raise
    except Exception as exc:  # pragma: no cover - defensive around Pillow details
        raise RecapCardUnavailable(f"生成战报卡片失败：{exc}") from exc
