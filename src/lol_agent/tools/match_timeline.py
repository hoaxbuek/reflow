from typing import Literal

from lol_agent.domain.review import EventType, Match
from lol_agent.domain.swings import clock, event_payload


def _gold_endpoint(match: Match, minute: int, scope: str) -> tuple[dict, str] | None:
    if scope == "team":
        tick = minute * 60_000
        point = min((point for point in match.gold_points
                     if point.team_delta is not None and abs(point.timestamp_ms - tick) <= 1_000),
                    key=lambda point: abs(point.timestamp_ms - tick), default=None)
        if point is None:
            return None
        return ({"minute": minute, "timestamp_ms": point.timestamp_ms, "gold_delta": point.team_delta,
                 "source": f"{match.match_id}@team-gold-{point.timestamp_ms}ms"},
                f"{minute} 分钟两队经济差 {point.team_delta:+d} 金币。")
    frame = next((frame for frame in match.frames if frame.minute == minute), None)
    if frame is None or frame.opponent_gold is None:
        return None
    delta = frame.player_gold - frame.opponent_gold
    return ({"minute": minute, "timestamp_ms": frame.timestamp_ms, "player_gold": frame.player_gold,
             "opponent_gold": frame.opponent_gold, "gold_delta": delta, "source": f"{match.match_id}@{minute}m"},
            f"{minute} 分钟个人经济 {frame.player_gold}，敌方 {frame.opponent_gold}，差额 {delta:+d} 金币。")


def compare_gold(match: Match | None, start_minute: int, end_minute: int, scope: Literal["personal", "team"]) -> dict:
    if start_minute >= end_minute:
        return {"error": "起始分钟必须早于结束分钟。", "code": "invalid_interval"}
    if match is None:
        return {"error": "请先导入带逐分钟经济快照的对局。"}

    endpoints = []
    missing = []
    sources = {}
    if scope == "team":
        label = "我方全队相对敌方全队"
    else:
        label = f"相对指定敌方 {match.comparison_id} 号" if match.comparison_id else "相对对位玩家"
    for minute in (start_minute, end_minute):
        result = _gold_endpoint(match, minute, scope)
        if result is None:
            missing.append(minute)
            continue
        endpoint, description = result
        endpoints.append(endpoint)
        sources[endpoint["source"]] = description
    if missing:
        minutes = "、".join(map(str, missing))
        return {"error": f"缺少 {minutes} 分钟的双方经济快照，无法计算区间变化。", "missing_minutes": missing,
                "endpoints": endpoints, "sources": sources}

    start, end = endpoints
    change = end["gold_delta"] - start["gold_delta"]
    return {
        "scope": scope, "change": change, "endpoints": endpoints, "sources": sources,
        "text": f"{label}的经济差从 {start_minute} 分钟的 {start['gold_delta']:+d} 金币 [{start['source']}]"
                f" 到 {end_minute} 分钟的 {end['gold_delta']:+d} 金币 [{end['source']}]，变化 {change:+d} 金币。",
    }


def match_events(
    match: Match | None, start_ms: int, end_ms: int, event_types: list[EventType] | None, limit: int
) -> dict:
    if start_ms >= end_ms:
        return {"error": "起始时间必须早于结束时间。", "code": "invalid_interval"}
    if match is None:
        return {"error": "请先导入带事件记录的对局时间线。"}
    eligible = sorted(
        ((index, event) for index, event in enumerate(match.key_events, start=1)
         if start_ms <= event.timestamp_ms <= end_ms and (not event_types or event.kind in event_types)),
        key=lambda entry: entry[1].timestamp_ms,
    )
    events = []
    for index, event in eligible[:limit]:
        source = f"{match.match_id}@event-{event.timestamp_ms}ms-{index}"
        events.append({**event_payload(match, event), "source": source})
    interval = f"{clock(start_ms)}–{clock(end_ms)}"
    if not match.key_events:
        text = "已导入的对局时间线未提供关键事件记录。"
    elif not events:
        text = f"现有记录中，{interval} 没有匹配的关键事件。"
    else:
        lines = [f"现有记录中，{interval} 有 {len(eligible)} 条匹配事件。"]
        lines.extend(f"{event['text']} [{event['source']}]" for event in events)
        if len(eligible) > limit:
            lines.append(f"已显示最早的 {limit} 条，可缩小时间范围继续查询。")
        text = "\n".join(lines)
    return {"start_ms": start_ms, "end_ms": end_ms, "count": len(eligible), "truncated": len(eligible) > limit,
            "events": events, "sources": {event["source"]: event["text"] for event in events}, "text": text}
