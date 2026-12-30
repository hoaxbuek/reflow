"""Mode knowledge-base catalog and routing policy.

Knowledge lives in one ``knowledge.json`` for maintainability, while ``Note.modes``
explicitly declares which logical knowledge base each note belongs to. A named
mode library never falls back to another library's notes.
"""

LIBRARIES = {
    "ranked": {
        "key": "ranked",
        "label": "排位知识库",
        "native_prefix": "mode/ranked/",
        "fallback_query": "复盘 线权 补刀 视野 装备 资源",
        "checklist": (
            "排位知识库复盘框架：先核对已确认分路同分钟的累计经济、对位经济差、补刀与等级，"
            "再对照装备节点、线权与视野控制，最后连接击杀、建筑与大型野怪事件判断资源交换是否划算。"
            "对位或分路未确认时明确说明并退到个人与全队事实，不虚构对位；原因候选必须给出可回看的验证条件。"
        ),
    },
    "normal": {
        "key": "normal",
        "label": "普通匹配知识库",
        "native_prefix": "mode/normal/",
        "fallback_query": "复盘 节奏 团队配合 阵容 阵亡 经济",
        "checklist": (
            "普通匹配知识库复盘框架：先看团队经济变化、个人阵亡与击杀参与发生的时间窗口，"
            "定位最影响局势的连续回合，再结合阵容分工给一个下一局能执行的动作。"
            "只评价本局选择、节奏和配合，不评价排位强度或段位高低；未确认对位时不做分路强弱排名。"
        ),
    },
    "aram": {
        "key": "aram",
        "label": "经典大乱斗知识库",
        "native_prefix": "mode/aram/",
        "fallback_query": "大乱斗 复盘 人数窗口 交换 再进场 经济",
        "checklist": (
            "经典大乱斗知识库复盘框架：不分析分路对线、线上压刀或传统分路插眼，也不使用海克斯强化机制解释本局。"
            "按双方存活人数与交火窗口、阵亡后再进场位置、伤害与承伤对象、团队经济变化推进顺序复盘。"
            "建议条件只写队友是否到位、是否首次接触、撤退是否受阻等可观察现象，不自造秒数或人数阈值。"
        ),
    },
    "aram_mayhem": {
        "key": "aram_mayhem",
        "label": "海克斯大乱斗知识库",
        "native_prefix": "mode/aram_mayhem/",
        "fallback_query": "海克斯大乱斗 复盘 强化边界 交换 阵亡",
        "checklist": (
            "海克斯大乱斗知识库复盘框架：先核对个人阵亡与再进场窗口、伤害与承伤角色、团队击杀交换和经济变化；"
            "当前客户端时间线未读取双方海克斯强化选项与触发数据，必须明确声明未核对强化配置，"
            "不得根据伤害高低或单次击杀反推选择了某个强化，也不得把结果简单归因于随机强化，强化相关判断列为回放核对项。"
            "不分析分路对线或传统压刀。"
        ),
    },
    "general": {
        "key": "general",
        "label": "通用口径知识库",
        "native_prefix": "",
        "fallback_query": "复盘 经济 补刀 事件 回看",
        "checklist": (
            "当前对局模式未识别（缺少有效队列字段）：可以检索通用复盘口径与已标注位置机制的知识，"
            "但不默认本局就是排位或匹配，不套用海克斯或大乱斗专属机制；优先陈述本局可核对数据，并提示模式信息缺失。"
        ),
    },
}

_NAMED = {"ranked", "normal", "aram", "aram_mayhem"}


def infer_library_from_question(query: str) -> str | None:
    text = (query or "").casefold()
    if ("海克斯" in text and "大乱斗" in text) or "aram mayhem" in text or "海克斯强化" in text:
        return "aram_mayhem"
    if "大乱斗" in text or "极地大乱斗" in text or "aram" in text:
        return "aram"
    if any(word in text for word in ("排位", "单双排", "灵活组排", "上分", "段位")):
        return "ranked"
    if any(word in text for word in ("普通匹配", "快速匹配", "匹配模式", "匹配局", "打匹配")):
        return "normal"
    return None


def resolve_knowledge_route(info: dict | None, queue_id: int | None, query: str) -> dict:
    """Return {key, label, policy, native_prefix} for search_notes.

    key in {'ranked','normal','aram','aram_mayhem'} -> dedicated modes-tagged pool.
    key == 'general' -> legacy non-mode pool (unknown queue compatibility or no-match general).
    key is None with policy 'restricted_mode' -> no external strategy notes at all.
    """
    if info is not None:
        mode_key = info["key"]
        if mode_key == "aram":
            key = "aram_mayhem" if (queue_id == 2400 or info.get("name") == "海克斯大乱斗") else "aram"
            return {**_lib_meta(key), "policy": "match_mode"}
        if mode_key in _NAMED:
            return {**_lib_meta(mode_key), "policy": "match_mode"}
        if mode_key in {"special", "custom"}:
            return {
                "key": None,
                "label": "无专属知识库（仅本局数据）",
                "native_prefix": "",
                "policy": "restricted_mode",
            }
        question_lib = infer_library_from_question(query)
        if question_lib:
            return {**_lib_meta(question_lib), "policy": "question_mode"}
        return {**_lib_meta("general"), "policy": "unknown_general"}

    question_lib = infer_library_from_question(query)
    if question_lib:
        return {**_lib_meta(question_lib), "policy": "question_mode"}
    return {**_lib_meta("general"), "policy": "legacy_general"}


def _lib_meta(key: str) -> dict:
    item = LIBRARIES[key]
    return {"key": key, "label": item["label"], "native_prefix": item["native_prefix"]}
