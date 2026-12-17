import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Minute = Annotated[int, Field(strict=True, ge=1, le=120)]
TimelineMs = Annotated[int, Field(strict=True, ge=0, le=7_200_000)]
EventType = Literal["CHAMPION_KILL", "BUILDING_KILL", "ELITE_MONSTER_KILL"]
IntervalAction = Literal["gold_change_between", "list_match_events"]
ReviewAction = Literal["lane_gold", "search_notes", "gold_swings", "unspent_gold"]
UtilityAction = Literal["calculate", "search_web"]
Action = ReviewAction | IntervalAction | UtilityAction | Literal["replay_timeline", "get_training_progress"]
UTILITY_ACTIONS = {"calculate", "search_web"}
INTERVAL_ACTIONS = {"gold_change_between", "list_match_events"}
Position = Literal["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
_TIME_RANGE = re.compile(
    r"(?<![\d:：-])(?P<start>\d{1,3}(?:[:：][0-5]\d)?)\s*(?:分钟)?\s*"
    r"(?:到|至|[-–—~～])\s*(?P<end>\d{1,3}(?:[:：][0-5]\d)?)"
    r"(?![\d:：])\s*(?P<unit>分钟)?"
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Frame(Input):
    minute: Minute
    player_gold: int = Field(strict=True, ge=0, le=200000)
    opponent_gold: int | None = Field(default=None, strict=True, ge=0, le=200000)
    timestamp_ms: int | None = None
    current_gold: int | None = None
    level: int | None = None
    xp: int | None = None
    lane_cs: int | None = None
    jungle_cs: int | None = None
    position: dict[str, int] | None = None
    # 对位者同一分钟的字段，用于等级差、补刀差和散金对比；客户端未提供时留空。
    opponent_current_gold: int | None = None
    opponent_level: int | None = None
    opponent_xp: int | None = None
    opponent_lane_cs: int | None = None
    opponent_jungle_cs: int | None = None

    @property
    def total_cs(self) -> int | None:
        return None if self.lane_cs is None and self.jungle_cs is None else (self.lane_cs or 0) + (self.jungle_cs or 0)

    @property
    def opponent_total_cs(self) -> int | None:
        if self.opponent_lane_cs is None and self.opponent_jungle_cs is None:
            return None
        return (self.opponent_lane_cs or 0) + (self.opponent_jungle_cs or 0)


class GoldPoint(Input):
    timestamp_ms: int = Field(ge=0)
    team_delta: int | None = None
    personal_delta: int | None = None


class GameEvent(Input):
    timestamp_ms: int = Field(ge=0)
    kind: str
    killer_id: int | None = None
    victim_id: int | None = None
    assisting_ids: list[int] = Field(default_factory=list)
    team_id: int | None = None
    position: dict[str, int] | None = None
    target: str | None = None
    lane_type: str | None = None


class PlayerPerformance(Input):
    gold_earned: int | None = Field(default=None, strict=True, ge=0)
    damage_to_champions: int | None = Field(default=None, strict=True, ge=0)
    damage_taken: int | None = Field(default=None, strict=True, ge=0)
    vision_score: int | None = Field(default=None, strict=True, ge=0)
    wards_placed: int | None = Field(default=None, strict=True, ge=0)
    wards_killed: int | None = Field(default=None, strict=True, ge=0)
    time_ccing_others: int | None = Field(default=None, strict=True, ge=0)
    total_heal: int | None = Field(default=None, strict=True, ge=0)
    minions_killed: int | None = Field(default=None, strict=True, ge=0)
    jungle_minions_killed: int | None = Field(default=None, strict=True, ge=0)


class MatchParticipant(Input):
    participant_id: int = Field(gt=0)
    champion_id: int | None = Field(default=None, gt=0)
    team_id: int | None = None
    is_player: bool = False
    position: Position | None = None
    performance: PlayerPerformance | None = None


class Match(Input):
    match_id: str = Field(pattern=r"^[\w-]{1,80}$")
    server: str = Field(min_length=1, max_length=40)
    patch: str = Field(min_length=1, max_length=32)
    frames: list[Frame] = Field(max_length=120)
    player_id: int | None = Field(default=None, gt=0)
    comparison_id: int | None = None
    player_champion_id: int | None = Field(default=None, strict=True, gt=0)
    opponent_champion_id: int | None = Field(default=None, strict=True, gt=0)
    player_position: Position | None = None
    opponent_position: Position | None = None
    player_performance: PlayerPerformance | None = None
    opponent_performance: PlayerPerformance | None = None
    gold_points: list[GoldPoint] = Field(default_factory=list)
    key_events: list[GameEvent] = Field(default_factory=list)
    participants: list[MatchParticipant] = Field(default_factory=list)

    def lane_gold(self, minute: int) -> int | None:
        for frame in self.frames:
            if frame.minute == minute and frame.opponent_gold is not None:
                return frame.player_gold - frame.opponent_gold
        return None

    def player_deaths(self) -> list["GameEvent"]:
        if self.player_id is None:
            return []
        return [event for event in self.key_events
                if event.kind == "CHAMPION_KILL" and event.victim_id == self.player_id]

    @model_validator(mode="after")
    def unique_minutes(self):
        if len({frame.minute for frame in self.frames}) != len(self.frames):
            raise ValueError("同一分钟出现了多条快照")
        return self


class Review(Input):
    question: str = Field(min_length=1, max_length=2000)
    match: Match | None = None
    reuse_match: bool = False
    replay_refs: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(default_factory=list, max_length=2)
    minute: Minute | None = None
    plan: list[Action] | None = Field(default=None, min_length=1, max_length=2)
    review_plan: bool = False
    training_goal: str | None = Field(default=None, min_length=1, max_length=240)

    @property
    def tool_command(self) -> tuple[UtilityAction, str] | None:
        match = re.match(r"^(计算|联网搜索)[：:\s]+(.+)$", self.question, flags=re.DOTALL)
        if match:
            return ("calculate" if match[1] == "计算" else "search_web", match[2].strip())
        return None

    @property
    def uses_utility_only(self) -> bool:
        return all(step in UTILITY_ACTIONS for step in self.plan) if self.plan else self.tool_command is not None

    @property
    def interval_ms(self) -> tuple[int, int] | None:
        match = _TIME_RANGE.search(self.question)
        if not match:
            return None
        start, end, unit = match.group("start", "end", "unit")
        if not unit and not any(mark in match[0] for mark in ("分钟", ":", "：")):
            return None

        def as_ms(value: str) -> int:
            minute, _, second = value.replace("：", ":").partition(":")
            return (int(minute) * 60 + int(second or 0)) * 1000

        return as_ms(start), as_ms(end)

    @property
    def event_types(self) -> list[EventType]:
        question = self.question
        buildings = ("推塔", "拆塔", "防御塔", "建筑", "水晶")
        monsters = ("小龙", "大龙", "男爵", "先锋", "野怪", "龙魂", "中立资源")
        kinds: list[EventType] = []
        if any(word in question for word in buildings):
            kinds.append("BUILDING_KILL")
        if any(word in question for word in monsters):
            kinds.append("ELITE_MONSTER_KILL")
        clauses = re.split(r"[、，,和与及或]", question)
        if any(word in question for word in ("人头", "单杀", "英雄击杀")) or any(
            "击杀" in clause and not any(word in clause for word in (*buildings, *monsters)) for clause in clauses
        ):
            kinds.append("CHAMPION_KILL")
        return kinds

    @property
    def requested_data_tool(self) -> IntervalAction | Literal["get_training_progress", "unspent_gold"] | None:
        question = self.question
        if any(word in question for word in ("训练进度", "补刀目标进度", "补刀训练达标")) or (
            any(word in question for word in ("训练目标", "补刀目标"))
            and any(word in question for word in ("进度", "达标", "完成"))
        ):
            return "get_training_progress"
        if any(word in question for word in ("散金", "可用金币", "没花掉", "挂在身上", "回城时机", "回城节奏")):
            return "unspent_gold"
        if self.interval_ms is None:
            return None
        economy = any(word in question for word in ("经济", "金币"))
        if economy and any(word in question for word in ("差", "变", "涨", "缩", "追", "拉", "领先", "落后", "反超")):
            return "gold_change_between"
        if self.event_types or any(word in question for word in ("关键事件", "发生", "团战", "事件")):
            if self.replay_refs and not self.event_types and "事件" not in question:
                return None
            return "list_match_events"
        return None

    @property
    def uses_no_match_tools(self) -> bool:
        if self.plan:
            return all(step in UTILITY_ACTIONS or step == "get_training_progress" for step in self.plan)
        return self.uses_utility_only or self.requested_data_tool == "get_training_progress"

    @property
    def follows_previous(self):
        return self.reuse_match or self.question.startswith(("那", "为什么", "为何", "怎么会", "这局", "这场")) or (
            self.asks_swings and not any(w in self.question for w in ("最新", "最近一局", "上一局")))

    @property
    def asks_cause(self):
        return any(word in self.question for word in ("为什么", "为何", "原因", "怎么会"))

    @property
    def asks_swings(self):
        return any(word in self.question for word in ("反超", "关键帧", "关键的帧", "转折", "经济突变", "经济波动", "逆转", "翻盘"))

    @model_validator(mode="after")
    def resolve_minute(self):
        if self.minute is None:
            if self.uses_no_match_tools or self.interval_ms is not None and (
                self.requested_data_tool in INTERVAL_ACTIONS or bool(INTERVAL_ACTIONS.intersection(self.plan or []))
            ):
                object.__setattr__(self, "minute", 15)
                return self
            mentioned = {int(m) for m in re.findall(r"(\d+)\s*分钟", self.question)}
            if (len(mentioned) > 1 and not self.replay_refs) or any(m < 1 or m > 120 for m in mentioned):
                raise ValueError("请选择一个 1 到 120 的分钟数")
            object.__setattr__(self, "minute", min(mentioned, default=15))
        return self


class Decision(Input):
    approval_id: str = Field(min_length=1, max_length=100)
    approve: bool
    plan: list[Action] | None = Field(default=None, min_length=1, max_length=2)


class ReviewPlan(Input):
    steps: list[ReviewAction] = Field(min_length=1, max_length=2)


class NextStep(Input):
    action: Literal["lane_gold", "search_notes", "gold_swings", "finish"]
