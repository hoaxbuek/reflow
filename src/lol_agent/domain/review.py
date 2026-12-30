import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Minute = Annotated[int, Field(strict=True, ge=1, le=120)]
TimelineMs = Annotated[int, Field(strict=True, ge=0, le=7_200_000)]
EventType = Literal["CHAMPION_KILL", "BUILDING_KILL", "ELITE_MONSTER_KILL"]
IntervalAction = Literal["gold_change_between", "list_match_events"]
ReviewAction = Literal["lane_gold", "search_notes", "gold_swings", "unspent_gold", "situation_at_minute"]
UtilityAction = Literal["calculate", "search_web"]
_CLOCK_TIME = re.compile(r"(?<!\d)(\d{1,3}):([0-5]\d)(?!\d)")
_MINUTE_MARK = re.compile(r"(?<!\d)(\d{1,3})\s*分钟")
_SITUATION_KEYWORDS = (
    "等级", "补刀", "劣势", "逆风", "错位", "顺风",
    "打野", "召唤师技能", "技能冷却", "传送", "tp", "引燃", "惩戒", "闪现",
    "该不该", "要不要", "能不能", "值不值", "怎么打", "怎么办", "支援", "游走", "转线", "换线",
    "控线", "慢推", "推线", "回推", "抢线", "单带", "分带", "带线",
    "接团", "打团", "开团", "开龙", "动龙", "先锋", "巢虫", "潮虫", "小龙", "大龙", "男爵", "龙魂",
    "中立资源", "资源团", "越塔", "强势边", "弱势边", "强弱势", "gank", "局势", "去哪",
)
_SITUATION_NON_ECON_WORDS = (
    "打野", "召唤师技能", "传送", "tp", "闪现", "支援", "控线", "推线", "先锋", "小龙", "大龙",
    "资源", "该不该", "要不要", "怎么打", "怎么办", "单带", "越塔",
)
_SITUATION_ADVICE_WORDS = (
    "该不该", "要不要", "能不能", "值不值", "怎么打", "怎么办", "如何", "建议", "做什么",
    "怎么做", "选哪个", "开龙", "动龙", "打龙", "去支援",
)
_PURE_ECON_PHRASES = ("经济差", "差多少经济", "双方经济", "金币是多少", "经济是多少", "领先多少", "落后多少")
Action = ReviewAction | IntervalAction | UtilityAction | Literal["replay_timeline"]
UTILITY_ACTIONS = {"calculate", "search_web"}
INTERVAL_ACTIONS = {"gold_change_between", "list_match_events"}
Position = Literal["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
POSITION_VALUES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
_TIME_RANGE = re.compile(
    r"(?<![\d:：-])(?P<start>\d{1,3}(?:[:：][0-5]\d)?)\s*(?:分钟)?\s*"
    r"(?:到|至|[-–—~～])\s*(?P<end>\d{1,3}(?:[:：][0-5]\d)?)"
    r"(?![\d:：])\s*(?P<unit>分钟)?"
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ParticipantFrameState(Input):
    position: dict[str, int] | None = None
    level: int | None = None
    total_gold: int | None = None
    current_gold: int | None = None
    lane_cs: int | None = None
    jungle_cs: int | None = None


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
    # 同一帧全部参赛者状态，供按官方位置定位双方打野和计算十人坐标关系；旧快照可为空。
    participants_state: dict[str, ParticipantFrameState] = Field(default_factory=dict)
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
    monster_type: str | None = None
    monster_subtype: str | None = None
    building_type: str | None = None
    tower_type: str | None = None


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
    spell1_id: int | None = None
    spell2_id: int | None = None
    perk_ids: list[int] = Field(default_factory=list, max_length=10)
    augment_ids: list[int] = Field(default_factory=list, max_length=6)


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
    queue_id: int | None = Field(default=None, ge=0)
    game_mode: str | None = None
    map_id: int | None = Field(default=None, gt=0)
    game_type: str | None = None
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
    def requested_data_tool(self) -> IntervalAction | Literal["unspent_gold"] | None:
        question = self.question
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
            return all(step in UTILITY_ACTIONS for step in self.plan)
        return self.uses_utility_only

    @property
    def has_time_anchor(self) -> bool:
        # 只认问题原文里的明确时间（数字+分钟 或 MM:SS）；不用 model_fields_set，因为图内 model_dump
        # 会把 validator 默认填的 minute=15 变成“已显式传入”，导致“几分钟刷新”这类问题误判。
        return bool(_MINUTE_MARK.search(self.question) or _CLOCK_TIME.search(self.question))

    @property
    def asks_hypothetical_matchup(self) -> bool:
        """明确换对手/假设对位（含“剑魔而不是奥拉夫”）走②假设对位逻辑，不混本局固定对位局势账本。"""
        q = self.question
        if ("而不是" in q or "而非" in q) and ("对位" in q or "对线" in q):
            return True
        return any(w in q for w in (
            "换个对手", "换一个对位", "假如对", "假设对", "如果对位", "如果我对", "如果我遇到",
        ))

    @property
    def requests_situation(self) -> bool:
        """第 M 分钟宏观局势问题走局势账本，纯经济差/区间事件/经济反超/假设对位等仍走原有专用工具。"""
        if self.asks_hypothetical_matchup:
            return False
        if not (self.match or self.replay_refs) or self.uses_no_match_tools or self.tool_command:
            return False
        if not self.has_time_anchor or self.asks_swings or self.requested_data_tool is not None:
            return False
        q = self.question.lower()
        if any(p in self.question for p in _PURE_ECON_PHRASES) and not any(
            w in q for w in _SITUATION_NON_ECON_WORDS
        ):
            return False
        return any(w in q for w in _SITUATION_KEYWORDS)

    @property
    def situation_fact_only(self) -> bool:
        """纯问事实（打野在哪/几条龙）只跑账本工具；问决策倾向时补一路方法检索。"""
        return not any(w in self.question.lower() for w in _SITUATION_ADVICE_WORDS)

    @property
    def requests_replay_context(self) -> bool:
        """问题是否真在问回放画面/时间片段；防止网页自动挂载回放引用后把普通提问截胡成同一模板。"""
        q = self.question
        if self.asks_swings:
            return True
        if any(w in q for w in ("画面", "镜头", "录像", "回放", "截图", "视频", "片段")):
            return True
        if "这波" in q or _CLOCK_TIME.search(q):
            return True
        if self.interval_ms is not None and any(w in q for w in ("发生", "事件", "击杀", "死", "团", "打")):
            return True
        if _MINUTE_MARK.search(q) and any(w in q for w in ("经济", "金币")) and not any(
            w in q for w in ("怎么", "为什么", "原因", "该不该", "胜率")
        ):
            return True
        return False

    @property
    def situation_target_ms(self) -> int:
        m = _CLOCK_TIME.search(self.question)
        if m:
            return min(7_200_000, (int(m.group(1)) * 60 + int(m.group(2))) * 1000)
        return (self.minute or 15) * 60_000

    @property
    def follows_previous(self):
        return self.reuse_match or self.question.startswith(("那", "为什么", "为何", "怎么会", "这局", "这场")) or (
            self.asks_swings and not any(w in self.question for w in ("最新", "最近一局", "上一局")))

    @property
    def asks_cause(self):
        return any(word in self.question for word in ("为什么", "为何", "原因", "怎么会"))

    @property
    def asks_swings(self):
        return any(
            word in self.question
            for word in ("反超", "关键帧", "关键的帧", "转折", "经济突变", "经济波动", "逆转", "翻盘")
        )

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
    # 知识库树重路由：action=search_notes 时可指定子库与新查询，允许对已完成的知识检索换分支再查。
    collection: Literal["baselines", "signatures", "roles", "methods", "review", "mechanics", "macro"] | None = None
    query: Annotated[str, Field(min_length=2, max_length=200)] | None = None
