from collections.abc import Callable
from typing import Annotated, Literal

from langchain_core.tools import tool
from pydantic import Field

from lol_agent.core.config import DEFAULT_VECTOR_MIN_SCORE, SearchSettings
from lol_agent.core.tool import ToolRegistry
from lol_agent.features.replay.models import replay_timeline_answer
from lol_agent.domain.review import EventType, Match, Minute, Position, TimelineMs
from lol_agent.domain.economy import spending_review
from lol_agent.domain.swings import analyze
from lol_agent.rag.retrieval import search
from lol_agent.tools.calculator import CalculatorTool
from lol_agent.tools.match_timeline import compare_gold, match_events
from lol_agent.tools.web_search import WebSearchTool

Topic = Literal["review", "vision", "control", "damage", "economy", "waves", "roam", "teamfight",
                "objectives", "invade"]
ROLE_LABELS = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "射手", "UTILITY": "辅助"}
FOCUS_QUERIES = {
    "time_ccing_others": "控制时长 控制技能 命中 跟进",
    "vision_score": "视野得分 有效视野",
    "wards_placed": "插眼 位置 时机",
    "wards_killed": "排眼 区域 控制",
    "damage_to_champions": "英雄伤害 总伤害 分均伤害 经济",
    "damage_per_minute": "分均伤害 总伤害 经济",
    "gold_earned": "经济 补刀 回城",
    "farm": "补刀 经济",
}


def infer_topic(question: str) -> Topic | None:
    lowered = question.lower()
    groups = [
        ("vision", ("视野", "插眼", "排眼")),
        ("control", ("控制",)),
        ("damage", ("伤害", "输出")),
        ("economy", ("经济", "金币", "补刀", "装备")),
        ("waves", ("兵线", "回城", "换血")),
        ("roam", ("游走", "转线", "传送")),
        ("teamfight", ("团战", "站位", "开团", "保护")),
        ("objectives", ("中立资源", "小龙", "先锋", "惩戒")),
        ("invade", ("入侵", "反野", "刷野", "击抓", "gank")),
    ]
    for topic, words in groups:
        if any(word in lowered for word in words):
            return topic
    if any(word in lowered for word in ("复盘", "提升", "改进", "建议", "练什么", "哪里", "评价", "怎么样", "如何")):
        return "review"
    return None


def role_context(match: Match | None) -> dict:
    if not match or not match.player_position or not match.player_performance:
        return {}
    player = match.player_performance
    opponent = match.opponent_performance
    last_timestamp = max(
        max((point.timestamp_ms for point in match.gold_points), default=0),
        max((frame.timestamp_ms or 0 for frame in match.frames), default=0),
    )
    duration = last_timestamp / 60000

    def farm(performance):
        if not performance or (performance.minions_killed is None and performance.jungle_minions_killed is None):
            return None
        return (performance.minions_killed or 0) + (performance.jungle_minions_killed or 0)

    def entry(key, label, player_value, opponent_value, unit="", compare=True):
        delta = player_value - opponent_value if player_value is not None and opponent_value is not None else None
        return {"key": key, "label": label, "player": player_value, "opponent": opponent_value,
                "delta": delta, "unit": unit, "compare": compare}

    economy = entry("gold_earned", "本局经济", player.gold_earned, opponent.gold_earned if opponent else None)
    damage = entry("damage_to_champions", "英雄伤害", player.damage_to_champions,
                   opponent.damage_to_champions if opponent else None)
    damage_per_minute = entry(
        "damage_per_minute", "分均伤害",
        round(player.damage_to_champions / duration) if duration > 0 and player.damage_to_champions is not None else None,
        round(opponent.damage_to_champions / duration)
        if duration > 0 and opponent and opponent.damage_to_champions is not None else None)
    farm_metric = entry("farm", "补刀", farm(player), farm(opponent))
    damage_taken = entry("damage_taken", "承受伤害", player.damage_taken,
                         opponent.damage_taken if opponent else None, compare=False)
    vision = entry("vision_score", "视野得分", player.vision_score, opponent.vision_score if opponent else None)
    metrics_by_position = {
        "UTILITY": [vision,
                    entry("time_ccing_others", "控制时长", player.time_ccing_others,
                          opponent.time_ccing_others if opponent else None, " 秒"),
                    entry("wards_placed", "插眼", player.wards_placed, opponent.wards_placed if opponent else None),
                    entry("wards_killed", "排眼", player.wards_killed, opponent.wards_killed if opponent else None)],
        "BOTTOM": [economy, damage, damage_per_minute, farm_metric],
        "MIDDLE": [economy, damage, damage_per_minute, farm_metric],
        "TOP": [damage, damage_taken, economy, farm_metric],
        "JUNGLE": [damage, damage_taken, vision, farm_metric],
    }
    metrics = metrics_by_position.get(match.player_position, [])
    comparable = [item for item in metrics if item["compare"] and item["delta"] is not None and item["opponent"]]
    focus = min(comparable, key=lambda item: item["delta"] / max(1, abs(item["opponent"]))) if comparable else None

    def format_metric(item):
        if item["player"] is None:
            return f"{item['label']}缺失"
        text = f"{item['label']} {item['player']}{item['unit']}"
        if item["opponent"] is not None:
            text += f"（对位 {item['opponent']}{item['unit']}，{item['delta']:+d}{item['unit']}）"
        return text

    return {
        "position": match.player_position,
        "position_label": ROLE_LABELS[match.player_position],
        "champion_id": match.player_champion_id,
        "opponent_champion_id": match.opponent_champion_id,
        "patch": match.patch,
        "metrics": metrics,
        "focus": focus,
        "source": f"{match.match_id}@role-performance",
        "text": "；".join(format_metric(item) for item in metrics),
    }


def utility_tools(search_settings: SearchSettings) -> ToolRegistry:
    return ToolRegistry(CalculatorTool(), WebSearchTool(settings=search_settings))


def review_tools(match: Match | None, notes, embeddings, search_settings: SearchSettings | None = None, *,
                 replay_clip: dict | None = None, training_progress: Callable[[], dict] | None = None,
                 vector_min_score: float = DEFAULT_VECTOR_MIN_SCORE, preferred_position: Position | None = None) -> ToolRegistry:
    @tool
    def lane_gold(minute: Minute) -> dict:
        """读取指定分钟的个人经济、等级、经验、补刀、位置和可用对位经济差。"""
        delta = match.lane_gold(minute) if match else None
        if match:
            frame = next((f for f in match.frames if f.minute == minute), None)
            if frame:
                parts = [f"{minute} 分钟你的累计经济是 {frame.player_gold} 金币"]
                result = {"player_gold": frame.player_gold, "source": f"{match.match_id}@{minute}m"}
                if delta is not None:
                    label = f"相对指定敌方 {match.comparison_id} 号的经济差" if match.comparison_id else "对位经济差"
                    parts.append(f"{label} {delta:+d} 金币")
                    result["gold_delta"] = delta
                    result["opponent_gold"] = frame.opponent_gold
                    if frame.timestamp_ms is not None:
                        result["timestamp_ms"] = frame.timestamp_ms
                else:
                    parts.append("缺少可确认的对位经济，无法计算差额")
                labels = {"current_gold": "可用金币", "level": "等级", "xp": "经验",
                          "lane_cs": "线上补刀", "jungle_cs": "野区补刀", "position": "坐标"}
                for field, label in labels.items():
                    value = getattr(frame, field)
                    if value is not None:
                        parts.append(f"{label} {value}")
                        result[field] = value
                return {**result, "text": "，".join(parts) + "。"}
        return {"error": f"缺少 {minute} 分钟的双方累计经济快照。"}

    @tool
    def search_notes(query: str, topic: Topic | None = None) -> dict:
        """按对局位置、版本和问题主题检索知识，并附带同位置赛后指标。"""
        topic = topic or infer_topic(query)
        context = role_context(match)
        position = match.player_position if match else None
        profile_position = position is None and preferred_position and not any(
            label in query.casefold() for label in (*ROLE_LABELS.values(), "上路", "中路", "下路", "adc")
        )
        if profile_position:
            position = preferred_position
        patch = match.patch if match else "general"
        query = query[:2000]
        retrieval = {"query": query, "patch": patch, "position": position,
                     "mode": "hybrid" if embeddings is not None else "keyword"}
        if profile_position:
            retrieval["position_source"] = "player_profile"
        hits = search(notes, query, patch, embeddings, position=position, vector_min_score=vector_min_score)
        if not hits:
            return {"error": "没有匹配到能回答这个问题的资料。", "code": "knowledge_missing",
                    "hits": [], "retrieval": retrieval}
        result = {"hits": [n.model_dump() for n in hits], "retrieval": retrieval}
        if context:
            result["context"] = {**context, "topic": topic}
            focus = context.get("focus")
            if focus:
                focus_query = FOCUS_QUERIES.get(focus["key"], focus["label"] + " 复盘")
                focus_hits = search(notes, focus_query, patch, embeddings, k=1, position=position,
                                    vector_min_score=vector_min_score)
                result["focus_hits"] = [note.model_dump() for note in focus_hits]
        return result

    @tool
    def gold_swings(scope: Literal["auto", "team", "personal"] = "auto") -> dict:
        """逐帧定位经济反超和最大的相邻帧变化。默认优先比较两队。"""
        return analyze(match, scope) if match else {"error": "需要导入对局时间线。"}

    @tool
    def gold_change_between(start_minute: Minute, end_minute: Minute,
                            scope: Literal["personal", "team"] = "personal") -> dict:
        """比较两个整分钟的经济差，返回变化和两张原始快照的引用。默认比较个人对位，可指定两队。"""
        return compare_gold(match, start_minute, end_minute, scope)

    @tool
    def list_match_events(start_ms: TimelineMs, end_ms: TimelineMs,
                          event_types: Annotated[list[EventType], Field(max_length=3)] | None = None,
                          limit: Annotated[int, Field(strict=True, ge=1, le=30)] = 20) -> dict:
        """按对局时间查询事件，起止时间均为毫秒且包含端点，可按击杀、建筑或大型野怪过滤。"""
        return match_events(match, start_ms, end_ms, event_types, limit)

    @tool
    def get_training_progress() -> dict:
        """读取当前用户与当前国服账号的补刀训练目标、已核对场次及逐局证据。"""
        if training_progress is None:
            return {"error": "当前入口未提供已绑定用户的训练数据。", "code": "training_unavailable"}
        return training_progress()

    @tool
    def unspent_gold(threshold: Annotated[int, Field(strict=True, ge=500, le=5000)] = 1300) -> dict:
        """检查逐分钟可用金币，找出长期挂在身上的散金时段和发生购买的分钟。"""
        return spending_review(match, threshold=threshold)

    @tool
    def replay_timeline(question: str, minute: Minute) -> dict:
        """按回放对局的真实快照、事件和已核验画面回答问题。"""
        return replay_timeline_answer(match, question, minute, replay_clip) if match else {"error": "需要导入回放对局。"}

    registry = ToolRegistry(lane_gold, search_notes, gold_swings, gold_change_between,
                            list_match_events, unspent_gold, get_training_progress, replay_timeline)
    for utility in utility_tools(search_settings or SearchSettings()).values():
        registry.register(utility)
    return registry
