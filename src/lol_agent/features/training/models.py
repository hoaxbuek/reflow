from datetime import datetime, timezone
from typing import Literal

from pydantic import Field, model_validator

from lol_agent.domain.review import Input, Position

# 目前可用缓存时间线核对的指标；视野得分需要赛后统计，暂不纳入。
Metric = Literal["cs", "gold", "deaths"]
METRIC_LABELS = {"cs": "补刀差", "gold": "对位经济差", "deaths": "死亡数"}
METRIC_RANGES = {"cs": (0, 200), "gold": (0, 20000), "deaths": (0, 30)}
METRIC_UNITS = {"cs": "刀", "gold": "金币", "deaths": "次"}


class TrainingGoalRequest(Input):
    game_id: str = Field(pattern=r"^[0-9]{1,20}$")
    metric: Metric = "cs"
    threshold: int | None = None
    # 旧客户端只发 max_deficit，保留为等价的补刀阈值。
    max_deficit: int | None = None

    @model_validator(mode="after")
    def resolve_threshold(self):
        if self.threshold is None:
            self.threshold = self.max_deficit
        if self.threshold is None:
            raise ValueError("请填写训练目标的阈值")
        low, high = METRIC_RANGES[self.metric]
        if not low <= self.threshold <= high:
            raise ValueError(f"{METRIC_LABELS[self.metric]}的阈值需要在 {low} 到 {high} 之间")
        return self


class CsSample(Input):
    game_id: str
    metric: Metric = "cs"
    position: Position | None = None
    timestamp_ms: int | None = None
    player_value: int | None = None
    opponent_value: int | None = None
    player_cs: int | None = None
    opponent_cs: int | None = None
    delta: int | None = None
    source: str | None = None
    status: Literal["met", "missed", "unavailable"]
    reason: str = ""


class CsGoal(Input):
    baseline: CsSample
    started_ms: int
    server: str
    metric: Metric = "cs"
    threshold: int | None = None
    # 补刀目标沿用的旧字段名，与新字段同步。
    max_deficit: int | None = None

    @model_validator(mode="after")
    def sync_threshold(self):
        value = self.threshold if self.threshold is not None else self.max_deficit
        if value is None:
            raise ValueError("训练目标缺少阈值")
        object.__setattr__(self, "threshold", value)
        object.__setattr__(self, "max_deficit", value)
        return self


def started_ms(value) -> int | None:
    if type(value) is int and value > 0:
        return value * 1000 if value < 100_000_000_000 else value
    if isinstance(value, str):
        try:
            instant = datetime.fromisoformat(value)
        except ValueError:
            return None
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        return int(instant.timestamp() * 1000)
    return None


def minute_ten(frames: list[dict]) -> dict | None:
    candidates = [
        frame for frame in frames
        if type(frame.get("timestamp")) is int and abs(frame["timestamp"] - 600_000) <= 1_000
    ]
    return min(candidates, key=lambda frame: abs(frame["timestamp"] - 600_000), default=None)


def _entry(frame: dict, participant_id: int) -> dict | None:
    entries = frame.get("participantFrames") or {}
    if isinstance(entries, dict):
        return entries.get(str(participant_id)) or entries.get(participant_id)
    if isinstance(entries, list):
        return next((entry for entry in entries if isinstance(entry, dict)
                     and entry.get("participantId") == participant_id), None)
    return None


def total_cs(frame: dict, participant_id: int) -> int | None:
    player = _entry(frame, participant_id)
    if not isinstance(player, dict):
        return None
    lane, jungle = player.get("minionsKilled"), player.get("jungleMinionsKilled")
    return lane + jungle if type(lane) is int and type(jungle) is int and lane >= 0 and jungle >= 0 else None


def total_gold(frame: dict, participant_id: int) -> int | None:
    player = _entry(frame, participant_id)
    if not isinstance(player, dict):
        return None
    gold = player.get("totalGold")
    return gold if type(gold) is int and gold >= 0 else None


def death_count(frames: list[dict], participant_id: int) -> int | None:
    """整局阵亡次数：统计 victimId 为本人且带有合法时间戳的击杀事件。"""
    deaths = None
    for frame in frames:
        events = frame.get("events")
        if not isinstance(events, list):
            continue
        if deaths is None:
            deaths = 0
        deaths += sum(1 for event in events
                      if isinstance(event, dict) and event.get("type") == "CHAMPION_KILL"
                      and event.get("victimId") == participant_id)
    return deaths
