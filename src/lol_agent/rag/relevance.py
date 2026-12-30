import re
from collections.abc import Set
from dataclasses import dataclass


_TOKEN = re.compile(r"[a-z0-9]+|(?=([\u4e00-\u9fff]{2}))")
_ROLES = ("上单", "打野", "中单", "射手", "辅助", "下路", "中路", "上路", "ADC")
_QUERY_FILLER = re.compile("|".join((
    *_ROLES, "英雄联盟", "这场比赛", "这局", "版本里", "版本中", "这个版本", "请问", "帮我",
    "怎么计算", "如何计算", "怎么算", "怎么判断", "怎么看", "该怎么", "怎么样",
    "为什么", "如何", "怎么", "多少", "哪些", "什么", "有没有", "是不是", "可不可以", "可以在", "可以",
)), re.IGNORECASE)
_DOMAIN_ANCHORS = frozenset({
    "经济", "金币", "补刀", "漏兵", "兵线", "推线", "慢推", "冻结", "线权", "回城", "换血", "传送",
    "伤害", "承伤", "控制", "视野", "插眼", "排眼", "守卫", "游走", "转线", "入侵", "刷野", "击抓",
    "团战", "站位", "开团", "保护", "侧翼", "前排", "风筝", "走砍", "深眼", "资源", "小龙", "先锋", "惩戒",
    "录像", "防抓",
})
_ATTACK_MOVE = re.compile(r"走\s*[aａ](?![a-z])")
_PATCH_FACT = re.compile(r"版本|补丁")
_CHANGE = re.compile(r"改了|改动|改变|变更|变化|更新|调整|加强|削弱|重做|数值|机制|刷新|冷却|多少钱")
_PATCH_NUMBER = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2})\s*(?:版本|补丁)|(?:版本|补丁)\s*(\d{1,2}\.\d{1,2})(?![\d.])")
_VERSION_FILLER = re.compile(rf"{_PATCH_NUMBER.pattern}|{_PATCH_FACT.pattern}|{_CHANGE.pattern}")
_MATCHUP = re.compile(
    r"(?:^|[\s，。！？])(?:上单|打野|中单|下路|辅助)?\s*"
    r"(?P<player>[\u4e00-\u9fffA-Za-z0-9·]{2,9}?)\s*"
    r"(?:对阵|对线|vs\.?|打(?!野|团|架|出|断|崩|龙|得|好|赢|输|不|起来|该|之前|之后|我|你|法|乱|资|装|伤|控|钱|架|波|残|成))\s*"
    r"(?P<opponent>[\u4e00-\u9fffA-Za-z0-9·]{2,9}?)"
    r"(?=\s*(?:[一二三四五六1-6]级|前期|后期|对线|该|怎么|如何|要|能|的|[，。！？?！]|$))",
    re.IGNORECASE,
)
_OBJECTIVE = re.compile(r"元素龙|小龙|大龙|纳什男爵|男爵|峡谷先锋|先锋|虚空巢虫")
_RESPAWN = re.compile(r"刷新|出生|重生")
_WHEN = re.compile(r"几分钟|几点|什么时候|多久|时间|时刻")
_CLOCK = r"(?:\d{1,3}[:：][0-5]\d|[\d一二三四五六七八九十两]+\s*分(?:钟)?)"
_RESPAWN_TIME = re.compile(
    rf"(?:{_RESPAWN.pattern})[^。！？；\n]{{0,24}}{_CLOCK}|{_CLOCK}[^。！？；\n]{{0,24}}(?:{_RESPAWN.pattern})"
)
_LEVEL = re.compile(r"([一二三四五六1-6])\s*级")
_LEVEL_NUMBERS = "一二三四五六"


@dataclass(frozen=True)
class ReferenceQuestion:
    versioned: bool
    entities: tuple[str, ...] = ()
    level: str | None = None
    respawn: bool = False
    patch: str | None = None

    def supports(self, text: str) -> bool:
        if any(entity.lower() not in text.lower() for entity in self.entities):
            return False
        if self.level and not re.search(rf"[{self.level}{_LEVEL_NUMBERS[int(self.level) - 1]}]\s*级", text):
            return False
        if self.respawn:
            return any(self.entities[0] in sentence and _RESPAWN_TIME.search(sentence)
                       for sentence in re.split(r"[。！？；\n]", text))
        return True


_NON_HERO_ENTITY_WORDS = (
    "大家", "我们", "你们", "自己", "队友", "对手", "玩家", "配合", "阵容", "兵线", "伤害",
    "资源", "装备", "技能", "普通", "匹配", "大乱斗", "海克斯", "怎么", "什么", "这个", "那个", "各",
)


def _clean_matchup_entity(raw: str) -> str | None:
    text = re.split(
        r"(?:几级|多少级|[一二三四五六七八九十\d]{1,2}级|前期|后期|好打|难打|厉害|怎么|如何|该|能|要|的)",
        raw, maxsplit=1,
    )[0].strip(" ，。！？:：")
    if len(text) < 2 or len(text) > 9 or any(word in text for word in _NON_HERO_ENTITY_WORDS):
        return None
    return text


def reference_question(question: str) -> ReferenceQuestion | None:
    versioned = bool(_PATCH_FACT.search(question) and _CHANGE.search(question))
    patch_match = _PATCH_NUMBER.search(question)
    patch = (patch_match[1] or patch_match[2]) if patch_match else None
    objective = _OBJECTIVE.search(question)
    if objective and _RESPAWN.search(question) and _WHEN.search(question):
        return ReferenceQuestion(versioned=True, entities=(objective[0],), respawn=True, patch=patch)
    matchup = _MATCHUP.search(question)
    if matchup and not any(name in _ROLES for name in matchup.groups()):
        player, opponent = (_clean_matchup_entity(g) for g in matchup.groups())
        if player and opponent:
            level = _LEVEL.search(question)
            number = level[1] if level else None
            if number and number in _LEVEL_NUMBERS:
                number = str(_LEVEL_NUMBERS.index(number) + 1)
            return ReferenceQuestion(versioned=versioned, entities=(player, opponent), level=number, patch=patch)
    if versioned:
        return ReferenceQuestion(versioned=True, patch=patch)
    return None


def tokens(text: str) -> set[str]:
    normalized = _ATTACK_MOVE.sub("走砍", text.lower())
    return {match.group(1) or match.group(0) for match in _TOKEN.finditer(normalized)}


def query_terms(query: str, *, versioned: bool = False) -> set[str]:
    if versioned:
        query = _VERSION_FILLER.sub(" ", query)
    terms = tokens(_QUERY_FILLER.sub(" ", query))
    if "被抓" in query or "抓死" in query:
        terms.add("防抓")
    return terms


def relevant_terms(terms: set[str], bag: Set[str], title: Set[str]) -> set[str]:
    shared = terms & bag
    anchors = terms & _DOMAIN_ANCHORS
    if anchors and not shared.intersection(anchors):
        return set()
    if len(shared) >= 2 or shared & title & _DOMAIN_ANCHORS or (len(terms) <= 2 and shared & _DOMAIN_ANCHORS):
        return shared
    return set()
