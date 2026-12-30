import base64
import binascii
import re

from pydantic import Field, SecretStr, field_validator, model_validator

from lol_agent.domain.review import Input, Match
from lol_agent.domain.swings import analyze, clock, event_payload, gold_scope


MAX_CLIP_MS = 90_000
MAX_GAME_MS = 120 * 60_000


class ReplayFileInput(Input):
    filename: str = Field(pattern=r"(?i)^[a-z][a-z0-9]{0,11}-[1-9][0-9]{0,17}\.rofl$")

    @property
    def platform(self) -> str:
        return self.filename.split("-", 1)[0]

    @property
    def game_id(self) -> str:
        return self.filename.split("-", 1)[1].rsplit(".", 1)[0]


class ReplayFrame(Input):
    offset_ms: int = Field(strict=True, ge=0, le=MAX_CLIP_MS)
    jpeg_base64: SecretStr = Field(min_length=8, max_length=200_000)

    @field_validator("jpeg_base64")
    @classmethod
    def require_jpeg(cls, value):
        try:
            data = base64.b64decode(value.get_secret_value(), validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("截图编码无效") from None
        if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
            raise ValueError("截图需要使用 JPEG")
        return value


class ReplayInput(Input):
    question: str = Field(min_length=1, max_length=1000)
    match: Match | None = None
    start_ms: int = Field(strict=True, ge=0, le=MAX_GAME_MS)
    duration_ms: int = Field(strict=True, gt=0, le=MAX_CLIP_MS)
    frames: list[ReplayFrame] = Field(min_length=2, max_length=10)

    @model_validator(mode="after")
    def frame_times_in_clip(self):
        offsets = [frame.offset_ms for frame in self.frames]
        if offsets != sorted(set(offsets)) or offsets[-1] >= self.duration_ms:
            raise ValueError("截图时间必须在片段内且严格递增")
        if self.start_ms + self.duration_ms > MAX_GAME_MS:
            raise ValueError("片段超出游戏时间范围")
        return self


def replay_evidence(request: ReplayInput) -> dict:
    start = request.start_ms
    end = start + request.duration_ms
    frames = [{"id": f"frame-{i}", "game_ms": start + frame.offset_ms, "offset_ms": frame.offset_ms}
              for i, frame in enumerate(request.frames, start=1)]
    match = request.match
    events = sorted((event for event in (match.key_events if match else []) if start <= event.timestamp_ms <= end),
                    key=lambda event: event.timestamp_ms)
    points = sorted(match.gold_points, key=lambda point: point.timestamp_ms) if match else []
    before = next((point for point in reversed(points) if point.timestamp_ms < start), None)
    after = next((point for point in points if point.timestamp_ms > end), None)
    gold = [point for point in points if start <= point.timestamp_ms <= end]
    # Boundary snapshots can be outside the clip. Their timestamps stay explicit.
    if before and start - before.timestamp_ms <= 65_000:
        gold.insert(0, before)
    if after and after.timestamp_ms - end <= 65_000:
        gold.append(after)
    return {
        "match_id": match.match_id if match else None,
        "player_champion_id": match.player_champion_id if match else None,
        "participants": [p.model_dump(exclude_none=True) for p in match.participants] if match else [],
        "frames": frames,
        "event_count": len(events),
        "events": [{"id": f"event-{i}", **event.model_dump(exclude_none=True)}
                   for i, event in enumerate(events[:60], start=1)],
        "gold": [{"id": f"gold-{i}", **point.model_dump(exclude_none=True)}
                 for i, point in enumerate(gold, start=1)],
    }


_CLOCK = re.compile(r"(?<!\d)(\d{1,3}):([0-5]\d)(?!\d)")
_MINUTE = re.compile(r"(\d{1,3})\s*分钟")
_MINUTE_RANGE = re.compile(r"(\d{1,3})\s*(?:分钟)?\s*[-–—~至到]\s*(\d{1,3})\s*分钟")
_TURNS = ("反超", "转折", "关键帧", "关键的帧", "关键时刻", "突变", "波动", "逆转", "翻盘", "最大变化", "变化最大")


def replay_timeline_answer(match: Match, question: str, minute: int, clip: dict | None) -> dict:
    times = [(int(m) * 60 + int(s)) * 1000 for m, s in _CLOCK.findall(question)]
    minutes = [int(m) * 60000 for m in _MINUTE.findall(question)]
    if prefix_range := _MINUTE_RANGE.search(question):
        minutes = [int(n) * 60000 for n in prefix_range.groups()]
    overview = None
    if times:
        if max(times) > MAX_GAME_MS:
            return {"error": "请提供 120 分钟以内的回放时间。"}
        if len(times) == 1:
            start, end = max(0, times[0] - 8000), times[0] + 8000
        else:
            start, end = min(times), max(times)
    elif minutes:
        start, end = min(minutes), max(minutes) + (59999 if len(minutes) == 1 else 0)
    elif any(word in question for word in _TURNS) and not (
        clip and any(word in question for word in ("这波", "片段", "短片"))
    ):
        overview = analyze(match, gold_scope(question))
        largest = overview.get("largest")
        start, end = (largest["start_ms"], largest["end_ms"]) if largest else (0, 60000)
    elif clip:
        start, end = clip["start_ms"], clip["end_ms"]
    else:
        start, end = minute * 60000, minute * 60000 + 59999

    lines = [f"回放对局 {match.match_id} · {clock(start)}–{clock(end)}。"]
    if overview is not None:
        if "error" in overview:
            lines.append(overview["error"])
        else:
            scope = "己方全队经济差" if overview["scope"] == "team" else "对位经济差"
            lines.append(f"{scope}的领先方变化 {len(overview['crossings'])} 次。最大相邻快照变化为 "
                         f"{largest['before']:+,} → {largest['after']:+,} 金币。")
            if overview["crossings"] and "反超" in question:
                for change in overview["crossings"][:8]:
                    side = "己方" if change["after"] > 0 else "敌方"
                    lines.append(f"{clock(change['start_ms'])}–{clock(change['end_ms'])} {side}反超，"
                                 f"经济差 {change['before']:+,} → {change['after']:+,} 金币。")
    else:
        snapshot_at = times[0] if len(times) == 1 else start
        player_frames = [
            frame
            for frame in match.frames
            if abs((frame.timestamp_ms if frame.timestamp_ms is not None else frame.minute * 60000) - snapshot_at)
            <= 1000
        ]
        gold = [point for point in match.gold_points if abs(point.timestamp_ms - snapshot_at) <= 1000]
        if player_frames:
            frame = player_frames[0]
            line = (
                f"{clock(frame.timestamp_ms if frame.timestamp_ms is not None else frame.minute * 60000)} 快照中，"
                f"你的累计金币为 {frame.player_gold:,}。"
            )
            if frame.opponent_gold is not None:
                line += (
                    f"对手累计金币为 {frame.opponent_gold:,}，对位经济差 {frame.player_gold - frame.opponent_gold:+,}。"
                )
            if "等级" in question and frame.level is not None:
                line += f"等级 {frame.level}。"
            if "补刀" in question and frame.lane_cs is not None:
                line += f"线上补刀 {frame.lane_cs}。"
            lines.append(line)
        if gold and gold[0].team_delta is not None:
            lines.append(f"同期己方全队经济差 {gold[0].team_delta:+,} 金币。")
        if not (player_frames or gold) and any(word in question for word in ("经济", "金币", "等级", "补刀")):
            lines.append(f"{clock(snapshot_at)} 缺少可核对的快照。")

    events = [event_payload(match, event) for event in sorted(match.key_events, key=lambda event: event.timestamp_ms)
              if start <= event.timestamp_ms <= end]
    if events:
        lines.append(f"该区间记录到 {len(events)} 条关键事件。" + ("以下是前 8 条。" if len(events) > 8 else ""))
        lines.extend(event["text"] for event in events[:8])
    else:
        lines.append("该区间没有记录到击杀、建筑摧毁或大型野怪击杀。")

    source = f"{match.match_id}@replay-{start}-{end}"
    result = {"source": source, "window": {"start_ms": start, "end_ms": end}, "key_events": events[:8]}
    visual = (
        [] if not clip else [item for item in clip["observations"] if all(start <= t <= end for t in item["times"])]
    )
    if visual:
        result["visual_source"] = f"{match.match_id}@clip-{clip['start_ms']}-{clip['end_ms']}"
        lines.append(f"匹配到已分析的回放画面 [{result['visual_source']}]。")
        lines.extend(f"{'、'.join(map(clock, item['times']))} {item['text']}" for item in visual)
        lines.append(clip["limitations"])
    elif any(
        word in question for word in ("为什么", "怎么输", "怎么打", "开团", "走位", "站位", "技能", "视野", "谁先")
    ):
        lines.append("时间线可以核对事件先后。开团意图、走位和技能细节需要对应时段的画面。")
    return {**result, "text": "\n".join(lines)}
