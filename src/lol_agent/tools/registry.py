import json
from pathlib import Path

import re
from typing import Annotated, Literal

from langchain_core.tools import tool
from pydantic import Field

from lol_agent.core.config import DEFAULT_VECTOR_MIN_SCORE, SearchSettings
from lol_agent.core.tool import ToolRegistry
from lol_agent.features.replay.models import replay_timeline_answer
from lol_agent.domain.review import EventType, Match, Minute, Position, TimelineMs
from lol_agent.domain.economy import spending_review
from lol_agent.domain.game_mode import describe_mode, mode_review_context, mode_statement
from lol_agent.domain.knowledge_base import LIBRARIES, resolve_knowledge_route
from lol_agent.domain.situation import build_situation
from lol_agent.domain.swings import analyze
from lol_agent.rag import lol101 as lol101_mod
from lol_agent.rag import hex101 as hex101_mod
from lol_agent.rag.hex_panel import format_picked_augments_text, player_augment_ids
from lol_agent.rag.stats_store import Hex101Store
from lol_agent.rag.aliases import expand_search_query
from lol_agent.rag.matchup import (build_matchup_hits, champions_in_query, matchup_entries,
                                   matchup_query_plan, resolve_patch_data)
from lol_agent.rag.stats_store import OpggStore
from lol_agent.rag.retrieval import (
    COLLECTION_PREFIXES,
    SEARCH_COLLECTIONS,
    matches_champions,
    matches_position,
    patch_line,
    search,
)
from lol_agent.tools.calculator import CalculatorTool
from lol_agent.tools.match_timeline import compare_gold, match_events
from lol_agent.tools.web_search import WebSearchTool

Topic = Literal["review", "vision", "control", "damage", "economy", "waves", "roam", "teamfight",
                "objectives", "invade"]
Collection = Literal["baselines", "signatures", "roles", "methods", "review", "mechanics", "macro"]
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


def _load_champion_names() -> dict[str, str]:
    try:
        payload = json.loads((Path(__file__).resolve().parents[1] / "rag" / "champion_names.json").read_text("utf-8"))
        result = {}
        for key, value in payload.get("champions", {}).items():
            title = value.get("name", "")
            hero_name = value.get("hero_name", "")
            result[str(key)] = f"{title} {hero_name}" if title and hero_name else (title or hero_name)
        return result
    except (OSError, ValueError):
        return {}


CHAMPION_NAMES = _load_champion_names()


def _load_champion_en_by_id() -> dict[int, str]:
    try:
        payload = json.loads((Path(__file__).resolve().parents[1] / "rag" / "champion_meta.json").read_text("utf-8"))
        return {int(key): meta["en"] for key, meta in payload.get("champions", {}).items()}
    except (OSError, ValueError):
        return {}


CHAMPION_EN_BY_ID = _load_champion_en_by_id()


OPGG_STORE = OpggStore()
HEX101_STORE = Hex101Store()


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _patch_line(version: str | None) -> str | None:
    match = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)*", (version or "").strip())
    return match[1] if match else None


def infer_position(question: str) -> Position | None:
    lowered = question.lower()
    for position, labels in (
        ("UTILITY", ("辅助",)),
        ("JUNGLE", ("打野",)),
        ("MIDDLE", ("中单", "中路")),
        ("TOP", ("上单", "上路")),
        ("BOTTOM", ("射手", "下路")),
    ):
        if any(label in lowered for label in labels):
            return position
    if re.search(r"(?<![a-z])ad(?:c)?(?![a-z])", lowered):
        return "BOTTOM"
    return None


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


def role_context(match: Match | None, *, position_override: Position | None = None) -> dict:
    position = position_override or (match.player_position if match else None)
    if not match or not position or not match.player_performance:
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
        "damage_per_minute",
        "分均伤害",
        round(player.damage_to_champions / duration)
        if duration > 0 and player.damage_to_champions is not None
        else None,
        round(opponent.damage_to_champions / duration)
        if duration > 0 and opponent and opponent.damage_to_champions is not None
        else None,
    )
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
    metrics = metrics_by_position.get(position, [])
    comparable = [item for item in metrics if item["compare"] and item["delta"] is not None and item["opponent"]]
    focus = min(comparable, key=lambda item: item["delta"] / max(1, abs(item["opponent"]))) if comparable else None

    unit_hints = {
        "gold_earned": "金币", "damage_to_champions": "点伤害", "damage_per_minute": "点伤害/分",
        "farm": "刀", "damage_taken": "点伤害", "vision_score": "分",
        "time_ccing_others": "秒", "wards_placed": "个", "wards_killed": "个",
    }

    def with_unit(value, item):
        unit = (item["unit"] or unit_hints.get(item["key"], "")).strip()
        return f"{value} {unit}" if unit else str(value)

    def format_metric(item):
        if item["player"] is None:
            return f"{item['label']}缺失（未记录个人数值）"
        head = f"{item['label']} {with_unit(item['player'], item)}"
        if item["opponent"] is None:
            return head + "（无对位数据，不作方向对比）"
        opp_text = with_unit(item["opponent"], item)
        delta = item["delta"]
        if delta is None:
            return head + f"（对位 {opp_text}，差额缺失）"
        abs_text = with_unit(abs(delta), item)
        if not item["compare"]:
            # 承伤等不作优劣判断的指标只陈述客观多少，不写领先/落后。
            relation = "比对手多" if delta > 0 else ("比对手少" if delta < 0 else "与对手持平，差值")
            return head + f"（对位 {opp_text}，{relation} {abs_text if delta else '0'}）"
        if delta > 0:
            rel = f"本方领先 {abs_text}"
        elif delta < 0:
            rel = f"本方落后 {abs_text}"
        else:
            rel = "与对位持平"
        return head + f"（对位 {opp_text}，{rel}）"

    if focus and focus["delta"] is not None:
        fd = focus["delta"]
        if fd < 0:
            pct = round(abs(fd) / max(1, abs(focus["opponent"])) * 100)
            focus_summary = (
                f"薄弱项结论：按相对差幅度衡量，当前最弱对比项为「{focus['label']}」，"
                f"本方 {with_unit(focus['player'], focus)}、对位 {with_unit(focus['opponent'], focus)}，"
                f"本方落后 {with_unit(abs(fd), focus)}（相对对位少约 {pct}%）。"
            )
        elif fd > 0:
            focus_summary = (
                f"薄弱项结论：可对比指标均未落后对位（相对最接近项为「{focus['label']}」，"
                f"本方领先 {with_unit(fd, focus)}）。"
            )
        else:
            focus_summary = f"薄弱项结论：可对比指标均未落后对位（「{focus['label']}」与对位持平）。"
    else:
        focus_summary = "薄弱项结论：缺少对位可比数据，无法判断相对薄弱项。"

    matchup_line = ""
    player_name = CHAMPION_NAMES.get(str(match.player_champion_id))
    opponent_name = CHAMPION_NAMES.get(str(match.opponent_champion_id))
    if player_name and opponent_name:
        matchup_line = f"本局英雄对位：{player_name} vs {opponent_name}。"
    elif player_name:
        matchup_line = f"本局英雄：{player_name}。"

    body = "；".join(format_metric(item) for item in metrics)
    full_text = f"{matchup_line}{body}。{focus_summary}" if body else f"{matchup_line}{focus_summary}"

    return {
        "position": position,
        "position_label": ROLE_LABELS[position],
        "champion_id": match.player_champion_id,
        "opponent_champion_id": match.opponent_champion_id,
        "player_champion_name": player_name,
        "opponent_champion_name": opponent_name,
        "patch": match.patch,
        "metrics": metrics,
        "focus": focus,
        "source": f"{match.match_id}@role-performance",
        "text": full_text,
    }


def utility_tools(search_settings: SearchSettings) -> ToolRegistry:
    return ToolRegistry(CalculatorTool(), WebSearchTool(settings=search_settings))


def resolve_retrieval_scope(match: Match | None, query: str) -> dict:
    """search_notes 与知识库树路由共用的口径：模式库、位置及其来源、路由策略。"""
    raw_info = describe_mode(match.queue_id, match.game_mode, match.map_id, match.game_type) if match else None
    route = resolve_knowledge_route(raw_info, match.queue_id if match else None, query)
    lib_key, policy = route["key"], route["policy"]
    named_lib = lib_key if lib_key in ("ranked", "normal", "aram", "aram_mayhem") else None
    non_lane = bool(raw_info and raw_info["lane_based"] is False)
    position = (
        None if (non_lane or named_lib in ("aram", "aram_mayhem")) else (match.player_position if match else None)
    )
    # 位置来源：优先本局对局字段；无对局或对局未带位置时，从问题措辞推断。
    position_source = None
    question_position = (infer_position(query)
                         if (match is None or not match.player_position) and not non_lane
                         and policy != "restricted_mode" else None)
    if question_position:
        position = question_position
        position_source = "question"
    return {"named_lib": named_lib, "position": position, "position_source": position_source,
            "policy": policy, "raw_info": raw_info, "non_lane": non_lane, "lib_key": lib_key,
            "label": route["label"]}


# 版本数据层的分路名称与 ROLE_LABELS 口径不同：这里按地图路线称呼，不按位置职责。
_PATCH_ROLE_LABELS = {"TOP": "上路", "JUNGLE": "打野", "MIDDLE": "中路", "BOTTOM": "下路", "UTILITY": "辅助"}


def _preferred_role(position: str | None, roles: list) -> str | None:
    """本局位置在数据层有记录时才用本局位置；未知时不退到该英雄的第一个可能位置冒充。"""
    return position if position in roles else None


def _mode_info(match: Match | None, scope: dict) -> dict | None:
    """本局模式说明与知识库路由策略，供模型判断证据边界并作为引用来源。"""
    raw_info = scope["raw_info"]
    if raw_info is None:
        return None
    info = {
        **raw_info, "library": scope["lib_key"], "library_label": scope["label"],
        "source": f"{match.match_id}@mode",
        "text": mode_statement(raw_info, scope["named_lib"], picked_augments=bool(player_augment_ids(match))),
    }
    if scope["policy"] == "question_mode":
        info["text"] += (
            "\n本次知识库由问题中明确指定的模式选定；若与本局队列不一致，库内知识只作该模式机制参考，不当作本局事实。"
        )
    elif scope["policy"] == "restricted_mode":
        info["text"] += "\n本次未命中任何模式专属知识库，禁止引用峡谷分路或其他模式的策略资料。"
    return info


def _retrieve(query, *, notes, embeddings, patch, position, named_lib, lib_key, topic, collection,
              champion_ids, vector_min_score):
    """在模式库内检索；首查为空时换一条查询重试一次。返回 (命中, 是否用了回退)。"""
    hits = search(notes, query, patch, embeddings, position=position,
                  vector_min_score=vector_min_score, mode_key=named_lib,
                  collection=collection, champion_ids=champion_ids)
    if hits:
        return hits, False
    if named_lib:
        fallback = f"{query} {LIBRARIES[named_lib]['fallback_query']}"[:2000]
        # 回退换词重查时去掉子库限制（仍在同一模式库内），避免子库内无结果时必然空查。
        return search(notes, fallback, patch, embeddings, position=position,
                      vector_min_score=vector_min_score, mode_key=named_lib,
                      collection=None, champion_ids=champion_ids), True
    if topic == "review" and position and lib_key == "general":
        broadened = f"{query} {ROLE_LABELS[position]} 复盘 经济 伤害 团队"
        return search(notes, broadened, patch, embeddings, position=position,
                      vector_min_score=vector_min_score, mode_key=None,
                      collection=None, champion_ids=champion_ids), True
    return hits, False


_LOL_HINTS = (
    "装备", "出装", "肉装", "符文", "天赋", "技能", "连招", "对线", "兵线", "打野", "上单", "中单", "射手", "辅助",
    "小龙", "大龙", "先锋", "推塔", "团战", "思路", "玩法", "换血", "补刀", "视野", "版本", "赛季", "排位",
)


def _is_lol_domain_question(query: str) -> bool:
    """区分游戏内未收录主题与完全无关领域（如烘焙），避免拿本局经济数据硬答无关问题。"""
    from lol_agent.rag.relevance import reference_question
    if infer_topic(query) or reference_question(query) or any(h in query for h in _LOL_HINTS):
        return True
    return any(name and name in query for name in CHAMPION_NAMES.values())


def _pool_size_for_collection(notes, *, patch, position, named_lib, collection, champion_ids) -> int:
    """与 search() 常规过滤链同口径计算当前作用域内子库候选数，用于空 collection 前置保护。"""
    eff_patch = patch_line(patch) or patch
    pool = [n for n in notes if n.patch in {"general", eff_patch}]
    if named_lib:
        pool = [n for n in pool if n.modes is not None and named_lib in n.modes]
    else:
        pool = [n for n in pool if not n.id.startswith("mode/")]
    if collection:
        pool = [n for n in pool if n.id.startswith(COLLECTION_PREFIXES[collection])]
    else:
        pool = [n for n in pool if not n.id.startswith("ref/")]
    pool = [n for n in pool if matches_champions(n, champion_ids)]
    if position:
        pool = [n for n in pool if matches_position(n, position)]
    return len(pool)


def _match_context(match: Match | None, scope: dict) -> dict | None:
    """本局确定性上下文：命名库且位置已确认时用位置赛后数据，否则用模式复盘指标。"""
    if not match:
        return None
    named_lib, position, non_lane = scope["named_lib"], scope["position"], scope["non_lane"]
    use_role = not named_lib or (named_lib in ("ranked", "normal") and position and not non_lane)
    return (role_context(match, position_override=position) if use_role
            else mode_review_context(match, scope["raw_info"], named_lib))


def _attach_focus_hits(result, context, *, notes, embeddings, patch, position, mode_key,
                       champion_ids, vector_min_score):
    """最落后的对比指标自动补一条对应检查点，让训练建议有可回看的依据。"""
    focus = context.get("focus")
    if not focus:
        return
    query = FOCUS_QUERIES.get(focus["key"], focus["label"] + " 复盘")
    hits = search(notes, query, patch, embeddings, k=1, position=position,
                  vector_min_score=vector_min_score, mode_key=mode_key, champion_ids=champion_ids)
    result["focus_hits"] = [note.model_dump() for note in hits]


def _attach_baseline_hits(result, *, notes, embeddings, patch, position, mode_key, champion_ids,
                          named_lib, non_lane, collection, vector_min_score):
    """位置基准自动附带：分位/匹配已知位置时补一条位置匹配的健康基准，
    不依赖模型是否主动选 baselines 子库（与 focus_hits 同构的确定性补充）。"""
    if not (position and named_lib in ("ranked", "normal") and not non_lane
            and collection != "baselines"):
        return
    hits = search(notes, f"{ROLE_LABELS[position]} 健康基准 参照", patch, embeddings, k=1,
                  position=position, vector_min_score=vector_min_score, mode_key=mode_key,
                  collection="baselines", champion_ids=champion_ids)
    if hits:
        result["baseline_hits"] = [note.model_dump() for note in hits]


def _matchup_hits(match: Match, notes, patch: str, provider=None) -> list[dict]:
    """手写对位笔记与版本化对位/出装数据；provider 默认用 OPGG_STORE（SQLite 按需查行）。"""
    hits = []
    entries = matchup_entries(notes, match.player_champion_id, match.opponent_champion_id,
                              patch=patch, limit=5, lane=match.player_position)
    entries.sort(key=lambda entry: (not entry["id"].startswith("role/"), entry["id"]))
    hits.extend(entries[:3])
    _, data, warn = resolve_patch_data(provider if provider is not None else OPGG_STORE, patch)
    if data is None:
        return hits
    warn_part = f"注意：{warn}。" if warn else ""
    data_patch = data.get_meta_value("patch")
    tier_filter = data.get_meta_value("tier_filter", "")
    region = data.get_meta_value("region", "")
    player_en = normalize_name(CHAMPION_EN_BY_ID.get(int(match.player_champion_id), ""))
    opponent_en = normalize_name(CHAMPION_EN_BY_ID.get(int(match.opponent_champion_id or 0), ""))
    player_roles = data.roles_for(player_en)
    opponent_roles = data.roles_for(opponent_en)
    player_role = _preferred_role(match.player_position, player_roles)
    if player_en and player_role and opponent_en:
        stats = data.matchup(player_en, player_role, opponent_en)
        if stats:
            hits.append({
                "id": f"patch-data/{data_patch}/{player_en}-vs-{opponent_en}",
                "patch": data_patch,
                "title": f"版本对位数据：{data_patch}",
                "source": f"OP.GG {region} {tier_filter} ranked",
                "text": (f"{warn_part}版本对位数据（{data_patch}，{tier_filter}）："
                         f"{CHAMPION_NAMES.get(str(match.player_champion_id), player_en)} 对 "
                         f"{CHAMPION_NAMES.get(str(match.opponent_champion_id or 0), opponent_en)} "
                         f"胜率 {stats['win_rate']}%（{int(stats['games']):,} 场，{stats['reliability']}），"
                         f"判定：{stats['label']}。数据为该版本聚合统计，不代表你的对局细节。"),
            })
    if player_en and player_role:
        role_label = _PATCH_ROLE_LABELS.get(player_role, player_role or "")
        build = data.build_for(player_en, player_role)
        if build:
            hits.append({
                "id": f"patch-build/{data_patch}/{player_en}-{player_role}",
                "patch": data_patch,
                "title": f"版本出装参照：{data_patch}",
                "source": "OP.GG ranked",
                "text": (f"{warn_part}版本出装参照（{data_patch}，{tier_filter}）："
                         f"{CHAMPION_NAMES.get(str(match.player_champion_id), player_en)}"
                         f"（{role_label}）{build['tier']}｜胜率 {build['win_rate']}%、"
                         f"登场 {build['pick_rate']}%、禁用 {build['ban_rate']}%｜"
                         f"符文：{build['runes']}｜核心装：{build['build']}｜鞋：{build['boots']}｜"
                         f"加点：{build['skills']}。聚合数据，具体对局仍以本局核对为准。"),
            })
        if opponent_en:
            opponent_role = _preferred_role(match.opponent_position, opponent_roles)
            opponent_build = data.build_for(opponent_en, opponent_role) if opponent_role else None
            if opponent_build:
                hits.append({
                    "id": f"patch-build/{data_patch}/{opponent_en}-{opponent_role}",
                    "patch": data_patch,
                    "title": f"版本出装参照（对手）：{data_patch}",
                    "source": "OP.GG ranked",
                    "text": (f"{warn_part}对手版本出装参照（{data_patch}）："
                             f"{CHAMPION_NAMES.get(str(match.opponent_champion_id or 0), opponent_en)}"
                             f"（{_PATCH_ROLE_LABELS.get(opponent_role, opponent_role or '')}）"
                             f"{opponent_build['tier']}｜符文：{opponent_build['runes']}｜"
                             f"核心装：{opponent_build['build']}｜加点：{opponent_build['skills']}。"
                             f"聚合数据，回放确认实际出装。"),
                })
    return hits


def _lol101_explicit_hits(query: str, match: Match | None, position: str | None) -> list[dict]:
    snap, _, warn = lol101_mod.resolve_snapshot(match.patch if match else None)
    if not snap:
        return []
    lane_q = infer_position(query)
    lane = lane_q or (match.player_position if match and match.player_position else None) or position
    if any(k in query for k in ("强度榜", "梯度", "排行", "胜率榜", "强度排")):
        entry = lol101_mod.format_strength_entry(snap, lane or "TOP", top_n=10, warn=warn)
        return [entry] if entry else []

    mentioned = champions_in_query(query)
    hero_id = mentioned[0] if mentioned else (match.player_champion_id if match else None)
    if hero_id is None:
        return []
    kinds = []
    if any(k in query for k in ("出装", "装备")):
        kinds.append("build")
    if any(k in query for k in ("符文", "天赋")):
        kinds.append("runes")
    if "加点" in query or ("技能" in query and ("升" in query or "点" in query)):
        kinds.append("skill_points")
    if any(k in query for k in ("刷野", "开野", "打野路线", "路线")):
        kinds.append("jungle")
    if "召唤师技能" in query:
        kinds.append("skills")
    if not kinds:
        kinds = ["build", "runes", "skills"]

    target_lane = lane
    lane_reason = "按问题指定分路" if lane_q else ("按本局已确认分路" if (match and match.player_position) else "")
    if "jungle" in kinds and target_lane != "JUNGLE":
        target_lane = "JUNGLE"
        lane_reason = "刷野路线取自打野分路数据"
    elif target_lane is None:
        target_lane = lol101_mod.best_lane_by_ratio(snap, hero_id)
        lane_reason = "按 101 统计该英雄常玩分路"
    if not target_lane:
        return []
    entry = lol101_mod.format_lane_guide(snap, hero_id, target_lane, kinds=kinds,
                                         lane_reason=lane_reason, warn=warn)
    if entry is None:
        alt = lol101_mod.best_lane_by_ratio(snap, hero_id)
        if alt and alt != target_lane:
            reason = f"所选分路无 {hero_id} 样本，改按 101 常玩分路"
            entry = lol101_mod.format_lane_guide(snap, hero_id, alt, kinds=kinds, lane_reason=reason, warn=warn)
    return [entry] if entry else []


def review_tools(match: Match | None, notes, embeddings, search_settings: SearchSettings | None = None, *,
                 replay_clip: dict | None = None,
                 vector_min_score: float = DEFAULT_VECTOR_MIN_SCORE) -> ToolRegistry:
    def match_mode_info():
        if not match:
            return None
        info = describe_mode(match.queue_id, match.game_mode, match.map_id, match.game_type)
        route = resolve_knowledge_route(info, match.queue_id, "")
        named = route["key"] if route["key"] in LIBRARIES and route["key"] != "general" else None
        return {
            **info, "library": route["key"], "library_label": route["label"],
            "source": f"{match.match_id}@mode",
            "text": mode_statement(info, named, picked_augments=bool(player_augment_ids(match))),
        }

    @tool
    def lane_gold(minute: Minute) -> dict:
        """读取指定分钟的个人经济、等级、经验、补刀、位置和可用对位经济差。"""
        mode_info = match_mode_info()
        non_lane = bool(mode_info and mode_info["lane_based"] is False)
        delta = match.lane_gold(minute) if match and not non_lane else None
        if match:
            frame = next((f for f in match.frames if f.minute == minute), None)
            if frame:
                prefix = f"{mode_info['label']} · " if non_lane else ""
                parts = [f"{prefix}{minute} 分钟你的累计经济是 {frame.player_gold} 金币"]
                result = {"player_gold": frame.player_gold, "source": f"{match.match_id}@{minute}m"}
                if mode_info:
                    result["game_mode"] = mode_info
                if delta is not None:
                    opp_name = (CHAMPION_NAMES.get(str(match.opponent_champion_id))
                                if match.opponent_champion_id else "")
                    label = (
                        f"相对对位对手 {opp_name}（英雄ID {match.opponent_champion_id}，"
                        f"指定敌方 {match.comparison_id} 号）的经济差"
                        if (match.comparison_id and opp_name)
                        else (f"相对指定敌方 {match.comparison_id} 号的经济差" if match.comparison_id else "对位经济差")
                    )
                    parts.append(f"{label} {delta:+d} 金币")
                    if frame.opponent_gold is not None:
                        parts.append(f"对手累计经济 {frame.opponent_gold} 金币")
                    result["gold_delta"] = delta
                    result["opponent_gold"] = frame.opponent_gold
                    if frame.timestamp_ms is not None:
                        result["timestamp_ms"] = frame.timestamp_ms
                else:
                    parts.append("非分路模式不使用分路对位差额" if non_lane else "缺少可确认的对位经济，无法计算差额")
                # 明写「你的」主语：紧跟在对手经济后若只写「等级/补刀」，模型容易误算到对手头上。
                labels = {"current_gold": "你的可用金币", "level": "你的等级", "xp": "你的经验",
                          "lane_cs": "你的补刀" if non_lane else "你的线上补刀",
                          "jungle_cs": "你的野区补刀", "position": "你的位置坐标"}
                for field, label in labels.items():
                    value = getattr(frame, field)
                    if value is not None:
                        parts.append(f"{label} {value}")
                        result[field] = value
                return {**result, "text": "，".join(parts) + "。"}
        return {"error": f"缺少 {minute} 分钟的双方累计经济快照。"}

    def _search_notes_impl(query: str, topic: Topic | None = None,
                           collection: Collection | None = None) -> dict:
        topic = topic or infer_topic(query)
        scope = resolve_retrieval_scope(match, query)
        named_lib, policy, lib_key = scope["named_lib"], scope["policy"], scope["lib_key"]
        raw_info, non_lane = scope["raw_info"], scope["non_lane"]
        position, position_source = scope["position"], scope["position_source"]
        kb_label = scope["label"]
        mode_info = _mode_info(match, scope)

        patch = match.patch if match else "general"
        query = query[:2000]
        champion_ids = (match.player_champion_id, match.opponent_champion_id) if match else None
        effective_collection = collection if collection in SEARCH_COLLECTIONS else None
        collection_fallback = None
        if effective_collection == "methods" and not named_lib:
            # 通用池没有模式方法子库，回退到常规池，避免必然空结果。
            collection_fallback = {"from": effective_collection, "reason": "no_methods_in_general_pool"}
            effective_collection = None
        if effective_collection is not None and _pool_size_for_collection(
            notes, patch=patch, position=position, named_lib=named_lib,
            collection=effective_collection, champion_ids=champion_ids,
        ) == 0:
            # 当前 mode/position/champion 作用域内该子库为空：回退常规池并在元数据记录。
            collection_fallback = {"from": effective_collection, "reason": "empty_collection_in_scope"}
            effective_collection = None
        retrieval = {
            "query": query, "patch": patch, "position": position,
            "mode": "hybrid" if embeddings is not None else "keyword",
            "knowledge_base": f"mode/{named_lib}" if named_lib else ("general" if lib_key == "general" else None),
            "knowledge_base_label": kb_label, "library_policy": policy,
            "collection": effective_collection,
        }
        if collection_fallback:
            retrieval["collection_fallback"] = collection_fallback
        if mode_info:
            retrieval["game_mode_key"] = mode_info["key"]
        if position_source:
            retrieval["position_source"] = position_source

        if policy == "restricted_mode":
            result = {
                "hits": [],
                "retrieval": retrieval,
                "code": "mode_library_unavailable",
                "message": f"本局为{raw_info['name']}（{raw_info['label']}），"
                           f"未配置专属知识库，已阻止引用其他模式策略笔记。",
                "knowledge_base_label": kb_label,
            }
            if mode_info:
                result["game_mode"] = mode_info
            context = mode_review_context(match, raw_info, None)
            if context:
                result["context"] = {**context, "topic": topic}
            return result

        # 海克斯大乱斗数据查询（本局海克斯模式问强化/出装/搭配，或点名海克斯强化数据）走 101 海克斯 SQLite 表。
        hex_hits = hex101_mod.build_hex_hits(HEX101_STORE, match, query, mode_info=mode_info)
        if hex_hits is not None:
            retrieval["hex101"] = True
            retrieval["mode"] = "sqlite-exact"
            hex_ver = (hex_hits.get("retrieval") or {}).get("hex101_version")
            if hex_ver:
                retrieval["hex101_version"] = hex_ver
            out_hex = {"hits": [], "matchup_hits": hex_hits["matchup_hits"], "matchup_focus": True,
                       "retrieval": retrieval, "knowledge_base_label": kb_label}
            if mode_info:
                out_hex["game_mode"] = mode_info
            return out_hex

        # 显式点名「101」查询国服强度榜、出装/符文/加点/打野路线：走离线 101 快照，不影响普通出装/打野问题。
        if "101" in query and not non_lane:
            e101 = _lol101_explicit_hits(query, match, position)
            if e101:
                retrieval["lol101_query"] = True
                return {"hits": [], "matchup_hits": e101, "matchup_focus": True,
                        "retrieval": retrieval, "knowledge_base_label": kb_label}

        m_plan = (matchup_query_plan(query, player_id=match.player_champion_id if match else None,
                                     opponent_id=match.opponent_champion_id if match else None,
                                     position=position) if not non_lane else None)
        if m_plan:
            m_hits = build_matchup_hits(notes, OPGG_STORE, m_plan, patch=patch)
            # 规则：OP.GG 有的用 OP.GG，OP.GG 没有的才用 101 补充（不把两套胜率同时给模型对比）。
            if m_plan.get("kind") == "hypothetical":
                has_opgg_rate = any(
                    h["id"].startswith("patch-hypo/") and not h["id"].startswith("patch-hypo-build")
                    for h in m_hits
                )
                if not has_opgg_rate:
                    snap, ver101, warn101 = lol101_mod.resolve_snapshot(patch)
                    found101 = lol101_mod.find_cards_for_pair(
                        snap, m_plan.get("player_id"), m_plan.get("target_id"), m_plan.get("lane"))
                    cards101 = [lol101_mod.format_matchup_card(
                        c, player_id=m_plan["player_id"], lane=l, snap=snap, warn=warn101, hypothetical=True)
                        for c, l in found101]
                    if cards101:
                        m_hits = cards101 + m_hits
                        retrieval["lol101_fallback_cards"] = len(cards101)
            elif m_plan.get("kind") == "recommendation" and not m_hits:
                snap, ver101, warn101 = lol101_mod.resolve_snapshot(patch)
                hero101 = m_plan.get("player_id") if m_plan.get("direction") == "self_opponents" else None
                lane101 = m_plan.get("lane")
                if hero101 and not lane101:
                    lane101 = lol101_mod.best_lane_by_ratio(snap, hero101)
                fb = (lol101_mod.format_recommendation_fallback(
                    snap, hero101, lane101, good=m_plan.get("good", True), warn=warn101)
                    if hero101 and lane101 else None)
                if fb:
                    m_hits = [fb]
                    retrieval["lol101_fallback_recommendation"] = True
            if m_hits:
                retrieval["matchup_query"] = m_plan
                # 假设对位与推荐榜不带本局 context，避免模型把本局对手数据混进假设/候选答案。
                return {"hits": [], "matchup_hits": m_hits, "matchup_focus": True,
                        "retrieval": retrieval, "knowledge_base_label": kb_label}

        expanded_query, query_expansions = expand_search_query(query)
        if query_expansions:
            retrieval["query_expansions"] = query_expansions
        champion_ids = (match.player_champion_id, match.opponent_champion_id) if match else None
        hits, fallback_used = _retrieve(expanded_query, notes=notes, embeddings=embeddings, patch=patch,
                                        position=position, named_lib=named_lib, lib_key=lib_key,
                                        topic=topic, collection=effective_collection,
                                        champion_ids=champion_ids, vector_min_score=vector_min_score)
        if fallback_used:
            retrieval["fallback_in_library"] = True
        wants_winrate = any(w in query for w in ("胜率", "几几开", "几成胜算", "谁占优", "好不好打"))
        if not hits:
            # 明确问本局对位胜率时，只要 OP.GG 有胜率卡就优先给胜率，不因文本笔记没命中而报知识缺失。
            if wants_winrate and match and match.player_champion_id and named_lib in ("ranked", "normal"):
                mu_all = _matchup_hits(match, notes, patch, provider=OPGG_STORE)
                rate_cards = [h for h in mu_all if h["id"].startswith("patch-data/")]
                if rate_cards:
                    direct = {"hits": [], "matchup_hits": [rate_cards[0]], "matchup_focus": True,
                              "retrieval": retrieval, "knowledge_base_label": kb_label}
                    if mode_info:
                        direct["game_mode"] = mode_info
                    return direct
            miss = {"error": "没有匹配到能回答这个问题的资料。", "code": "knowledge_missing",
                    "hits": [], "retrieval": retrieval, "knowledge_base_label": kb_label}
            if mode_info:
                miss["game_mode"] = mode_info
            context = _match_context(match, scope)
            if context and _is_lol_domain_question(query):
                # 游戏内主题未收录攻略时仍提供本局确定性指标，但非游戏领域问题不强行套本局数据。
                miss["context"] = {**context, "topic": topic}
                if position_source:
                    miss["context"]["position_source"] = position_source
            return miss

        result = {"hits": [note.model_dump() for note in hits], "retrieval": retrieval,
                  "knowledge_base_label": kb_label}
        if mode_info:
            result["game_mode"] = mode_info
        context = _match_context(match, scope)
        if context:
            result["context"] = {**context, "topic": topic}
            if position_source:
                result["context"]["position_source"] = position_source
            _attach_focus_hits(result, context, notes=notes, embeddings=embeddings, patch=patch,
                               position=position, mode_key=named_lib, champion_ids=champion_ids,
                               vector_min_score=vector_min_score)
        _attach_baseline_hits(result, notes=notes, embeddings=embeddings, patch=patch,
                              position=position, mode_key=named_lib, champion_ids=champion_ids,
                              named_lib=named_lib, non_lane=non_lane,
                              collection=effective_collection, vector_min_score=vector_min_score)
        if match and match.player_champion_id and named_lib in ("ranked", "normal"):
            matchup_hits = _matchup_hits(match, notes, patch, provider=OPGG_STORE)
            has_opgg_rate = any(h["id"].startswith("patch-data/") for h in matchup_hits)
            if has_opgg_rate:
                # OP.GG 有该对位胜率：纯用 OP.GG，不混 101 胜率。
                result["matchup_hits"] = matchup_hits[:4]
                if wants_winrate:
                    rate_cards = [h for h in matchup_hits if h["id"].startswith("patch-data/")]
                    if rate_cards:
                        others = [h for h in matchup_hits if h["id"] != rate_cards[0]["id"]]
                        result["matchup_hits"] = [rate_cards[0], *others[:1]]
                        result["matchup_focus"] = True
            else:
                # OP.GG 无该对位胜率时才用 101 补充。
                snap101, _, warn101 = lol101_mod.resolve_snapshot(patch)
                card101, _ = lol101_mod.find_matchup_card(
                    snap101, match.player_champion_id, match.opponent_champion_id, match.player_position)
                if card101:
                    entry101 = lol101_mod.format_matchup_card(
                        card101, player_id=match.player_champion_id, lane=match.player_position,
                        snap=snap101, warn=warn101, hypothetical=False)
                    result["matchup_hits"] = [entry101, *matchup_hits][:4]
                    result["matchup_focus"] = True
                    retrieval["lol101_fallback_cards"] = 1
                else:
                    result["matchup_hits"] = matchup_hits[:4]
        return result

    @tool
    def search_notes(query: str, topic: Topic | None = None,
                     collection: Collection | None = None) -> dict:
        """按本局模式所属知识库、位置与版本检索知识，并附带对应模式的确定性指标或边界说明。

        collection 是检索角度：baselines=健康基准参照，signatures=数据模式签名，
        roles=位置职责清单，methods=本模式对局方法，review=口径说明，macro=宏观打法框架。
        省略时检索常规方法层（不含参照基准与签名层）。它只在当前模式库内过滤，不会改变知识库分区。
        """
        result = _search_notes_impl(query, topic=topic, collection=collection)
        if match and isinstance(result, dict) and result.get("code") != "mode_library_unavailable":
            picked_text = format_picked_augments_text(match, HEX101_STORE)
            if picked_text:
                sec_id = f"{match.match_id}@picked-augments"
                result["situation_sections"] = {**(result.get("situation_sections") or {}), sec_id: picked_text}
                result["sources"] = {**(result.get("sources") or {}), sec_id: picked_text}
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
    def unspent_gold(threshold: Annotated[int, Field(strict=True, ge=500, le=5000)] = 1300) -> dict:
        """检查逐分钟可用金币，找出长期挂在身上的散金时段和发生购买的分钟。"""
        return spending_review(match, threshold=threshold)

    @tool
    def replay_timeline(question: str, minute: Minute) -> dict:
        """按回放对局的真实快照、事件和已核验画面回答问题。"""
        return (
            replay_timeline_answer(match, question, minute, replay_clip) if match else {"error": "需要导入回放对局。"}
        )

    @tool
    def situation_at_minute(question: str, minute: Minute) -> dict:
        """读取指定分钟的全员位置（按官方分路定位双方打野）、召唤师技能配置与基础冷却参考、资源与防御塔账本、位置代理及同时间段画面观察。"""
        if match is None:
            return {"error": "需要导入对局时间线才能读取指定分钟局势。"}
        return build_situation(match, minute, question=question, replay_clip=replay_clip,
                               mode_info=match_mode_info(), notes=notes)

    registry = ToolRegistry(lane_gold, search_notes, gold_swings, gold_change_between,
                            list_match_events, unspent_gold, replay_timeline, situation_at_minute)
    for utility in utility_tools(search_settings or SearchSettings()).values():
        registry.register(utility)
    return registry
