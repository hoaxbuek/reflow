"""散金与回城时机：用逐分钟可用金币判断金币是否长期挂在身上。"""
from lol_agent.domain.review import Match
from lol_agent.domain.swings import clock

DEFAULT_HOARD_THRESHOLD = 1300
DEFAULT_MIN_PURCHASE = 300
CONTINUOUS_MS = 65000


def _continuous(previous, current) -> bool:
    if previous is None or current is None:
        return False
    gap = current - previous
    return 0 < gap <= CONTINUOUS_MS


def unspent_series(match: Match) -> list[dict]:
    """逐分钟可用金币，对位者存在时一并返回。"""
    series = []
    for frame in sorted(match.frames, key=lambda f: f.minute):
        if frame.current_gold is None and frame.opponent_current_gold is None:
            series.append({"minute": frame.minute, "unspent": None, "opponent_unspent": None, "delta": None,
                           "source": f"{match.match_id}@{frame.minute}m-unspent"})
            continue
        delta = None
        if frame.current_gold is not None and frame.opponent_current_gold is not None:
            delta = frame.current_gold - frame.opponent_current_gold
        series.append({"minute": frame.minute, "unspent": frame.current_gold,
                       "opponent_unspent": frame.opponent_current_gold, "delta": delta,
                       "source": f"{match.match_id}@{frame.minute}m-unspent"})
    return series


def purchases(match: Match, min_spend: int = DEFAULT_MIN_PURCHASE) -> list[dict]:
    """可用金币明显下降的相邻分钟，视为发生了一次购买。收入会抵消一部分支出，因此数值是下限估计。"""
    points = []
    previous = None
    for frame in sorted(match.frames, key=lambda f: f.minute):
        value = frame.current_gold
        stamp = frame.timestamp_ms if frame.timestamp_ms is not None else frame.minute * 60000
        if value is None:
            previous = None
            continue
        if previous is not None and _continuous(previous["timestamp_ms"], stamp):
            spent = previous["unspent"] - value
            if spent >= min_spend:
                points.append({"minute": frame.minute, "from_minute": previous["minute"], "spent": spent,
                               "unspent_before": previous["unspent"], "unspent_after": value,
                               "source": f"{match.match_id}@{frame.minute}m-unspent"})
        previous = {"minute": frame.minute, "timestamp_ms": stamp, "unspent": value}
    return points


def hoarding_windows(match: Match, threshold: int = DEFAULT_HOARD_THRESHOLD) -> list[dict]:
    """连续多个分钟可用金币不低于阈值的时段。"""
    windows = []
    current = None
    previous = None
    for frame in sorted(match.frames, key=lambda f: f.minute):
        value = frame.current_gold
        stamp = frame.timestamp_ms if frame.timestamp_ms is not None else frame.minute * 60000
        continuous = _continuous(previous, stamp) if previous is not None else False
        if value is None or value < threshold:
            if current:
                windows.append(current)
                current = None
            previous = None
            continue
        if current is None or not continuous:
            if current:
                windows.append(current)
            current = {"start_minute": frame.minute, "end_minute": frame.minute, "minutes": 1, "peak": value}
        else:
            current["end_minute"] = frame.minute
            current["minutes"] += 1
            current["peak"] = max(current["peak"], value)
        previous = stamp
    if current:
        windows.append(current)
    for window in windows:
        window["source"] = f"{match.match_id}@{window['end_minute']}m-unspent"
        window["text"] = (f"{window['start_minute']}–{window['end_minute']} 分钟可用金币持续不低于 {threshold}，"
                          f"最高 {window['peak']} 金币")
    return [window for window in windows if window["minutes"] >= 2]


def spending_review(match: Match | None, *, threshold: int = DEFAULT_HOARD_THRESHOLD,
                    min_spend: int = DEFAULT_MIN_PURCHASE) -> dict:
    if match is None:
        return {"error": "请先导入带逐分钟可用金币的对局。", "code": "match_missing"}
    series = unspent_series(match)
    usable = [point for point in series if point["unspent"] is not None]
    if not usable:
        return {"error": "客户端未提供逐分钟可用金币，无法判断散金和回城时机。", "code": "unspent_missing"}
    spent_points = purchases(match, min_spend)
    windows = hoarding_windows(match, threshold)
    owned_sources = {point["source"]: f"{point['minute']} 分钟可用金币 {point['unspent']}"
                     for point in usable}

    lines = [f"共 {len(usable)} 个分钟快照记录了可用金币。"]
    if spent_points:
        total = sum(point["spent"] for point in spent_points)
        lines.append(f"观察到 {len(spent_points)} 次金币明显下降（购买），累计至少花掉 {total} 金币。")
        for point in spent_points:
            lines.append(f"{point['from_minute']}–{point['minute']} 分钟可用金币 "
                         f"{point['unspent_before']} → {point['unspent_after']}，至少支出 {point['spent']} 金币 "
                         f"[{point['source']}]")
    else:
        lines.append("相邻快照之间没有观察到明显的金币支出。")
    if windows:
        lines.append(f"有 {len(windows)} 段可用金币长期挂在身上（不低于 {threshold}）。")
        for window in windows:
            lines.append(f"{window['text']} [{window['source']}]")
    else:
        lines.append(f"没有连续两分钟以上的可用金币超过 {threshold}，散金控制得比较及时。")

    cheapest = min(usable, key=lambda point: point["unspent"])
    lines.append(f"全程最低可用金币出现在 {cheapest['minute']} 分钟，为 {cheapest['unspent']} 金币。")

    return {"threshold": threshold, "series": series, "purchases": spent_points, "hoarding": windows,
            "sources": owned_sources, "text": "\n".join(lines)}
