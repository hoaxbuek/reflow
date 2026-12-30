from collections import Counter

from lol_agent.domain.review import GameEvent, GoldPoint, Match


def clock(ms):
    seconds = ms // 1000
    return f"{seconds // 60:02}:{seconds % 60:02}"


def participant_label(match, participant_id):
    if participant_id is None:
        return "未知参赛者"
    participant = next((p for p in match.participants if p.participant_id == participant_id), None)
    if participant:
        label = "玩家" if participant.is_player else f"{participant_id} 号"
        return f"{label}(英雄 {participant.champion_id})" if participant.champion_id else label
    return f"{participant_id} 号"


def event_text(match, event: GameEvent):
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


def event_payload(match, event):
    return {**event.model_dump(), "text": event_text(match, event)}


def window_events(match, start, end):
    return [event_payload(match, event) for event in match.key_events if start < event.timestamp_ms <= end]


def replay_clip_for_events(events):
    if not events:
        return None
    priority = {"CHAMPION_KILL": 0, "ELITE_MONSTER_KILL": 1, "BUILDING_KILL": 2}
    anchor = min(events, key=lambda event: (priority.get(event["kind"], 3), event["timestamp_ms"]))
    start = max(0, anchor["timestamp_ms"] - 4_000)
    end = min(anchor["timestamp_ms"] + 8_000, 7_200_000)
    kind = anchor["kind"]
    kind_labels = {"CHAMPION_KILL": "英雄击杀", "ELITE_MONSTER_KILL": "大型野怪击杀",
                   "BUILDING_KILL": "建筑摧毁"}
    if kind == "CHAMPION_KILL":
        question = (
            "请复盘这段经济反超：击杀前后画面里可见的行动是什么？谁先开？双方队友是否跟上？只陈述画面能确认的部分。"
        )
    elif kind == "ELITE_MONSTER_KILL":
        question = (
            "请复盘这段经济反超：大型野怪击杀前后，双方的位置、"
            "接团意愿和资源交换在画面中是否可见？只陈述画面能确认的部分。"
        )
    elif kind == "BUILDING_KILL":
        question = (
            "请复盘这段经济反超：建筑被摧毁前后，双方的位置和防守或推进动作在画面中是否可见？只陈述画面能确认的部分。"
        )
    else:
        question = "请复盘这段经济反超：关键事件前后画面里可见的行动是什么？只陈述画面能确认的部分。"
    return {
        "start_ms": start,
        "end_ms": end,
        "duration_ms": end - start,
        "anchor_event": anchor,
        "anchor_label": f"以 {clock(anchor['timestamp_ms'])} 的{kind_labels.get(kind, '关键事件')}为锚点",
        "question": question,
    }


def gold_scope(question: str) -> str:
    if any(word in question for word in ("全队", "团队", "两队", "全场", "双方队伍")):
        return "team"
    if any(
        word in question for word in ("个人", "对位", "对线", "我什么时候", "我何时", "我几分", "我的经济", "我反超")
    ):
        return "personal"
    if any(word in question for word in ("我方", "我们")):
        return "team"
    return "auto"


def analyze(match: Match, scope: str):
    points = sorted(match.gold_points, key=lambda p: p.timestamp_ms)
    if not points:
        points = [GoldPoint(timestamp_ms=f.timestamp_ms if f.timestamp_ms is not None else f.minute * 60000,
                            personal_delta=match.lane_gold(f.minute))
                  for f in sorted(match.frames, key=lambda f: f.minute)]
    if scope == "auto":
        scope = "team" if any(p.team_delta is not None for p in points) else "personal"
    label = "我方全队相对敌方全队" if scope == "team" else (
        f"个人相对指定敌方 {match.comparison_id} 号" if match.comparison_id else "个人相对对位玩家")
    previous = last_nonzero = biggest = None
    crossings = []
    usable = 0
    for point in points:
        value = point.team_delta if scope == "team" else point.personal_delta
        t = point.timestamp_ms
        if previous and not 0 < t - previous[0] <= 65000:
            previous = last_nonzero = None
        if value is None:
            previous = last_nonzero = None
            continue
        if previous:
            usable += 1
            step = (*previous, t, value)
            if biggest is None or abs(value - previous[1]) > abs(biggest[3] - biggest[1]):
                biggest = step
        if value:
            if last_nonzero and last_nonzero[1] * value < 0:
                crossings.append((*last_nonzero, t, value))
            last_nonzero = (t, value)
        previous = (t, value)

    if not usable:
        return {"error": f"{label}缺少可连续比较的经济帧。"}
    lines = [f"{label}，在连续快照中观察到 {len(crossings)} 次领先方变化。"]
    windows = []
    kinds = {"CHAMPION_KILL": "英雄击杀", "BUILDING_KILL": "建筑摧毁", "ELITE_MONSTER_KILL": "大型野怪击杀"}
    for start, before, end, after in crossings:
        direction = "我方反超" if after > 0 else "敌方反超"
        counts = Counter(e.kind for e in match.key_events if start < e.timestamp_ms <= end)
        events = "、".join(f"{kinds.get(k, k)} {n} 次" for k, n in counts.items())
        desc = f"{clock(start)}–{clock(end)} {direction}：{before:+d} → {after:+d} 金币，变化 {after-before:+d}"
        lines.append(desc + (f"；同期记录到{events}" if events else "") + "。")
        details = window_events(match, start, end)
        if details:
            lines.append("原始事件：" + "；".join(item["text"] for item in details) + "。")
        windows.append({"start_ms": start, "end_ms": end, "before": before, "after": after,
                        "events": dict(counts), "event_details": details,
                        "replay_clip": replay_clip_for_events(details)})
    start, before, end, after = biggest
    lines.append(f"相邻快照中最大经济差变化在 {clock(start)}–{clock(end)}，{before:+d} → {after:+d} 金币。")
    largest_details = window_events(match, start, end)
    if largest_details and not any(window["start_ms"] == start and window["end_ms"] == end for window in windows):
        lines.append("最大变化窗口原始事件：" + "；".join(item["text"] for item in largest_details) + "。")
    return {"scope": scope, "crossings": windows,
            "largest": {"start_ms": start, "end_ms": end, "before": before, "after": after},
            "largest_event_details": largest_details,
            "source": f"{match.match_id}@gold-timeline", "text": "\n".join(lines)}
