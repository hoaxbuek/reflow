"""位置×英雄类型与时间阶段方法论的确定性归类（不猜事实；每条归类都带可信度说明）。"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

STAGE_ORDER = ("early", "mid", "late")
STAGES = {
    "early": {
        "label": "前期（对线期）", "range_text": "0 分钟至 14 分钟",
        "currency": "等级差、补刀与镀层、河道与野区线权、第一轮中立资源",
        "action": "抢等级节点、算打野路线、定推线还是控线、尽量不送首波赏金",
    },
    "mid": {
        "label": "中期（转线期）", "range_text": "14 分钟至 25 分钟",
        "currency": "边线兵线位置、传送与游走响应速度、关键成装节点、围绕资源团的视野",
        "action": "不死守一条线，按先推边线、抢视野、接团或换塔的节奏，分清分带牵制还是抱团推压",
    },
    "late": {
        "label": "后期（决胜期）", "range_text": "25 分钟以后",
        "currency": "大龙与远古龙控制权、兵线推进深度、核心输出存活率、赏金与容错",
        "action": "不在无视野或少人时单吃抓单；单带要有传送、视野或队友换资源兜底，团战先打能安全处理的最近目标",
    },
}

POS_TAGS = {"TOP": "top", "JUNGLE": "jg", "MIDDLE": "mid", "BOTTOM": "adc", "UTILITY": "sup"}
POS_CN = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "下路射手", "UTILITY": "辅助"}

# 仅匹配玩家主动设定自身类型的措辞（“按刺客/当大核/作为坦克”），不把“对面刺客怎么打”误判成玩家类型。
_QUESTION_TYPE_RULES = {
    "TOP": [
        (("按单带", "当单带", "作为单带", "按决斗", "单带决斗型打法"), "duelist"),
        (("按坦克", "当坦克", "作为坦克", "坦克开团型打法"), "tank"),
        (("按远程", "按半图", "远程消耗/半图", "半图型打法"), "ranged_global"),
    ],
    "JUNGLE": [
        (("按抓人", "当抓人", "按节奏型打野", "节奏/抓人型"), "gank"),
        (("按刷子", "当刷子", "按发育型打野", "刷子/发育型"), "farm"),
        (("按坦克打野", "当坦克打野", "按保护型打野", "坦克/保护型打野"), "tank"),
    ],
    "MIDDLE": [
        (("按法师", "当法师", "按控制法师", "推线/控制法师"), "mage"),
        (("按刺客", "当刺客", "作为刺客", "刺客/游走型"), "assassin"),
        (("按功能中单", "按支援型中单", "功能/支援型打法"), "utility_roam"),
    ],
    "BOTTOM": [
        (("按压制", "当压制型射手", "按对线型射手", "对线/压制型"), "lane_bully"),
        (("按大核", "当大核", "作为大核", "发育/大核型"), "hypercarry"),
        (("按poke", "按功能射手", "当poke", "功能/poke型"), "utility_poke"),
    ],
    "UTILITY": [
        (("按硬辅", "当硬辅", "作为硬辅", "硬辅/开团型"), "engage"),
        (("按软辅", "当软辅", "作为软辅", "软辅/保护型"), "enchanter"),
        (("按法辅", "当法辅", "作为法辅", "法辅/消耗型"), "mage_sup"),
    ],
}

_STAGE_PART_RE = {
    "early": re.compile(r"前期：(?P<body>.*?)\s*中期："),
    "mid": re.compile(r"中期：(?P<body>.*?)\s*后期："),
    "late": re.compile(r"后期：(?P<body>.*)$"),
}


@lru_cache(maxsize=2)
def load_playstyle_map() -> dict:
    path = Path(__file__).resolve().parents[1] / "rag" / "playstyle_archetypes.json"
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {"archetypes": [], "explicit": {}, "champion_roles": {}}


def classify_stage(minute: int) -> dict:
    """规则时间分段：0–14 前期、14–25 中期、25 分钟以后后期。"""
    m = max(0, int(minute))
    if m < 14:
        return {"key": "early", **STAGES["early"]}
    if m < 25:
        return {"key": "mid", **STAGES["mid"]}
    return {"key": "late", **STAGES["late"]}


def archetype_meta(position: str, key: str) -> dict | None:
    return next((a for a in load_playstyle_map().get("archetypes", [])
                 if a["position"] == position and a["key"] == key), None)


def archetype_label(position: str, key: str | None) -> str:
    if not key:
        return "未明确细分类型"
    meta = archetype_meta(position, key)
    return meta["label"] if meta else key


def archetype_note_id(position: str, key: str) -> str | None:
    meta = archetype_meta(position, key)
    return f"ref/macro/arch-{meta['short_pos']}-{key}" if meta else None


def pos_stage_note_id(position: str) -> str:
    return f"ref/macro/pos-stage-{POS_TAGS.get(position, 'top')}"


def _fallback_archetype(position: str, roles: list[str]) -> str | None:
    """仅在客户端官方定位标签能较干净区分时辅助归类；区分不了宁肯返回 None。"""
    rs = set(roles)
    if position == "TOP":
        if "tank" in rs and "fighter" not in rs:
            return "tank"
        if "marksman" in rs:
            return "ranged_global"
        if "fighter" in rs:
            return "duelist"
        return None
    if position == "JUNGLE":
        if "tank" in rs and "fighter" not in rs:
            return "tank"
        if "mage" in rs and "assassin" not in rs:
            return "farm"
        return None
    if position == "MIDDLE":
        if "assassin" in rs and "mage" not in rs:
            return "assassin"
        if "mage" in rs and "assassin" not in rs and "support" not in rs:
            return "mage"
        return None
    if position == "UTILITY":
        if "tank" in rs:
            return "engage"
        if "support" in rs and "mage" not in rs and "tank" not in rs:
            return "enchanter"
    # BOTTOM 官方 roles 都是 marksman，区分不了对线压制与发育大核，非示例不猜。
    return None


def hero_assignment(position: str | None, champion_id: int | None) -> dict | None:
    if position not in POS_TAGS or not champion_id:
        return None
    return (load_playstyle_map().get("assignments", {}).get(position) or {}).get(str(champion_id))


def classify_archetype(position: str | None, champion_id: int | None, question: str = "") -> tuple[str | None, str]:
    """返回 (archetype_key | None, 归类依据说明)。优先级：玩家指定 > 全英雄显式画像 > 客户端标签兜底。"""
    if position not in POS_TAGS:
        return None, "官方位置未确认或非分路位置，不按位置类型归类"
    q = (question or "").lower()
    for words, key in _QUESTION_TYPE_RULES.get(position, []):
        if any(w.lower() in q for w in words):
            return key, "按玩家问题中主动指定的自身类型"
    entry = hero_assignment(position, champion_id)
    if entry:
        return entry["key"], entry["basis"]
    roles = (load_playstyle_map().get("champion_roles") or {}).get(str(champion_id), []) if champion_id else []
    fb = _fallback_archetype(position, roles)
    if fb:
        return fb, "该英雄在此非常规分路，按客户端官方定位标签辅助归类"
    return None, "该英雄在此非常规分路未列入显式画像，按该位置通用阶段原则"


def extract_stage_part(note_text: str, stage_key: str) -> str:
    """从 '前期：… 中期：… 后期：…' 单段笔记中提取当前阶段那一句。"""
    pat = _STAGE_PART_RE.get(stage_key)
    if not pat or not note_text:
        return ""
    m = pat.search(note_text)
    return (m.group("body").strip() if m else "")
