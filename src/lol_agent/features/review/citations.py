import re
from collections.abc import Collection
from decimal import Decimal
from unicodedata import normalize

from lol_agent.features.review.context import evidence_refs


CITATION = re.compile(r"\[([^\[\]\n]+)\]")
_DIGITS = {letter: value for value, letter in enumerate("零一二三四五六七八九")}
_DIGITS.update({"〇": 0, "两": 2})
_CHINESE_PLACES = {"十": 10, "百": 100, "千": 1000}
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?:[+\-−负]\s*)?(?:\d+(?:,\d{3})*(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)"
)
_UNIT = re.compile(
    r"\s*(?:多|余)?\s*(?:个\s*)?"
    r"(金[币幣]|块|点经济|分钟|秒钟?|补刀|刀|等级|级|次|点伤害|个百分点|%|成|人头|(?:大|小)?波(?:兵线?|线))"
)
_METRIC = re.compile(
    r"(累计金币|累计经济|总金币|总经济|本局经济|可用金币|金币|经济|线上补刀|野区补刀|补刀|等级|英雄伤害|伤害|击杀|人头)"
    r"\s*(?:是|为|有|[:：])?\s*(?:约|大约|快|将近|近)?\s*$"
)
_DIRECTION = re.compile(
    r"(领先|落后|少于|多于|多了|少了|缩小|减少|收敛|亏损|亏|高|低|经济差|金币差|补刀差|差额|(?<!至)少|(?<!至)多|差)"
    r"(?:了)?\s*(?:约|大约|快|将近|近)?\s*(?:是|为|[:：])?\s*(?:约|大约|快|将近|近)?\s*$"
)
_COOLDOWN_CONTEXT = re.compile(
    r"(?:大招|冷却|CD|闪现|传送|点燃|治疗|虚弱|净化|屏障|疾跑|惩戒|技能|[QWER]\s*技能)"
    r"\s*(?:基础)?\s*(?:冷却|CD)?\s*(?:转好)?\s*(?:还差|差|剩余|还有|剩|是|为|约为?|[:：])?\s*$",
    re.I,
)
_METRIC_UNITS = {
    **dict.fromkeys(
        ("金币", "金幣", "块", "点经济", "经济", "累计金币", "累计经济", "总金币", "总经济", "本局经济"),
        "gold",
    ),
    "可用金币": "current_gold",
    **dict.fromkeys(("补刀", "刀", "线上补刀", "野区补刀"), "cs"),
    **dict.fromkeys(("等级", "个等级", "级"), "level"),
    **dict.fromkeys(("秒", "秒钟"), "second"),
    **dict.fromkeys(("伤害", "英雄伤害", "点伤害"), "damage"),
    **dict.fromkeys(("人头", "击杀"), "kill"),
    "成": "%",
}
_SELF_SUBJECTS = ("我方", "本方", "己方", "你")
_ENEMY_SUBJECTS = ("对手", "敌方", "对面", "对方")
_POSITIVE_WORDS = {"领先", "多于", "多了", "多", "高"}
_NEGATIVE_WORDS = {"落后", "少于", "少了", "少", "低"}
_SHRINK_WORDS = {"缩小", "减少", "收敛"}
EVIDENCE_TITLES = {
    "lane_gold": "对局分钟快照",
    "gold_change_between": "经济区间端点",
    "gold_swings": "对局经济时间线",
    "list_match_events": "对局事件",
    "replay_timeline": "回放时间线",
    "situation_at_minute": "第M分钟局势账本",
    "calculate": "计算结果",
}


def valid_inline_citations(text: str, allowed: Collection[str], *, required: bool = True) -> bool:
    refs = CITATION.findall(text)
    return (bool(refs) or not required) and all(ref in allowed for ref in refs) and not re.search(
        r"[\[\]]", CITATION.sub("", text),
    )


def _decimal(raw: str) -> Decimal:
    sign = -1 if raw.startswith(("-", "−", "负")) else 1
    digits = raw.lstrip("+-−负").strip()
    if digits[0].isdecimal():
        return sign * Decimal(digits.replace(",", ""))
    if all(char in _DIGITS for char in digits):
        return sign * Decimal("".join(str(_DIGITS[char]) for char in digits))
    total = section = digit = 0
    for char in digits:
        if char in _DIGITS:
            digit = _DIGITS[char]
        elif char == "万":
            total += (section + digit or 1) * 10_000
            section = digit = 0
        else:
            section += (digit or 1) * _CHINESE_PLACES[char]
            digit = 0
    return sign * Decimal(total + section + digit)


def _subject_of(left: str, direction_start: int) -> str | None:
    prefix = left[:direction_start].rstrip()
    if prefix.endswith(_SELF_SUBJECTS):
        return "self"
    if prefix.endswith(_ENEMY_SUBJECTS):
        return "enemy"
    return None


def _quantities(text: str):
    text = normalize("NFKC", CITATION.sub("", text))
    for number in _NUMBER.finditer(text):
        left = text[max(0, number.start() - 28):number.start()]
        raw = number[0]
        digits_only = re.sub(r"^[+\-−负]\s*", "", raw)
        # 「一两/两三/三四」等相邻递增数字汉字连写是概数区间，不拼成 12/23/34。
        if 2 <= len(digits_only) <= 3 and all(ch in _DIGITS for ch in digits_only):
            seq = [_DIGITS[ch] for ch in digits_only]
            if all(b == a + 1 for a, b in zip(seq, seq[1:])):
                continue
        suffix = _UNIT.match(text, number.end())
        direction = _DIRECTION.search(left)
        label = _METRIC.search(left[:direction.start()] if direction else left)
        word = direction[1] if direction else ""
        gap_unit = {"经济差": "gold", "金币差": "gold", "补刀差": "cs"}.get(word)
        metric = label[1] if label else gap_unit
        unit = _METRIC_UNITS.get(metric, metric)
        raw_suffix = suffix[1] if suffix else None
        if raw_suffix and "波" in raw_suffix:
            suffix_unit = "wave"
        else:
            suffix_unit = _METRIC_UNITS.get(raw_suffix, raw_suffix) if raw_suffix else None
        if raw_suffix == "块" and metric is None and not direction and abs(_decimal(raw)) < 10:
            # 规避「跟打野一块推塔」等口语「一块」被误判为 1 金币。
            continue
        if unit and suffix_unit and unit != suffix_unit and (unit, suffix_unit) not in {
            ("current_gold", "gold"), ("kill", "次"),
        }:
            yield unit, "contradiction", _decimal(number[0])
            continue
        unit = unit or suffix_unit
        if unit is None:
            continue
        if unit == "分钟" and re.search(r"(?:每|每隔)\s*$", left):
            continue
        # 「下一次/先核对一个/再核对一次」是行为指令，不是数据断言；沿用每分钟豁免的先例。
        if unit in {"次", "个"} and re.search(r"(?:每|每隔|下|先|再)\s*$|再[\u4e00-\u9fff]{1,2}$", left):
            continue
        value = _decimal(raw)
        if raw_suffix == "成":
            value *= 10
        if unit == "second" and _COOLDOWN_CONTEXT.search(left):
            # 技能/召唤师技能冷却秒数与通用回城/刷新时间差分桶，避免跨指标数值碰撞。
            yield "cooldown_second", "value", abs(value)
            continue
        subject = _subject_of(left, direction.start()) if direction else None
        if subject and word in _POSITIVE_WORDS | _NEGATIVE_WORDS:
            # 统一折算为本方视角带符号差值：对手领先 = 本方负差值，对手落后 = 本方正差值。
            magnitude = abs(value)
            favours_self = (word in _POSITIVE_WORDS) == (subject == "self")
            yield unit, "delta", magnitude if favours_self else -magnitude
            continue
        if word in {"落后", "少于", "少了", "少", "低", "亏损", "亏"}:
            value = -abs(value)
        elif word in {"领先", "多于", "多了", "多", "高"} and value < 0:
            # Contradictory sign and wording cannot establish a fact.
            yield unit, "contradiction", value
            continue
        if word in _SHRINK_WORDS:
            # 「缩小/减少了 N」对应差值向负方向变化 N，与来源「变化 -N」对齐。
            yield unit, "value", -abs(value)
            continue
        comparison = "value"
        if direction:
            comparison = (
                "gap" if word in {"经济差", "金币差", "补刀差", "差额", "差"} and raw[0] not in "+-−负" else "delta"
            )
        yield unit, comparison, value


def unsupported_quantity_facts(text: str, sources: dict[str, str], refs: Collection[str]) -> list[str]:
    """Return readable labels for quantities in text that no cited source supports."""
    known = {fact for ref in refs for fact in _quantities(sources[ref]) if fact[1] != "contradiction"}
    known.update((unit, "gap", abs(value)) for unit, kind, value in tuple(known) if kind == "delta")
    bad = []
    for fact in _quantities(text):
        if fact not in known:
            unit, kind, value = fact
            label = f"{unit}/{kind}/{format(value.normalize(), 'f')}"
            if label not in bad:
                bad.append(label)
    return bad


def grounded_quantities(text: str, sources: dict[str, str], refs: Collection[str]) -> bool:
    """Require each stated quantity to match a cited metric, unit and direction."""
    return not unsupported_quantity_facts(text, sources, refs)


def answer_citations(state: dict) -> list[dict]:
    request = state["request"]
    match = request.get("match") or {}
    catalog = {}
    aliases = {}
    for item in state["evidence"]:
        tool = item["tool"]
        records = {
            ident: {"id": ident, "text": text, "tool": tool, "title": EVIDENCE_TITLES.get(tool, "对局依据")}
            for ident, text in evidence_refs(item).items()
        }
        if match and tool not in {"calculate", "search_web"}:
            for record in records.values():
                record.update(match_id=match["match_id"], server=match["server"])
        if source := item.get("source"):
            records[source].update({key: item[key] for key in ("timestamp_ms", "window", "largest") if key in item})
            if tool == "lane_gold":
                records[source]["minute"] = request["minute"]
        context = item.get("context") or {}
        if ref := context.get("source"):
            records[ref]["title"] = (context.get("label") if context.get("kind") == "mode"
                                     else f"{context['position_label']}赛后数据")
        if visual := item.get("visual_source"):
            records[visual]["title"] = "回放画面观察"
            if clip := state.get("replay_clip"):
                records[visual]["window"] = {key: clip[key] for key in ("start_ms", "end_ms")}
        if tool == "replay_timeline":
            for record in records.values():
                record["replay_refs"] = list(request.get("replay_refs", []))
        samples = [*item.get("endpoints", []), *item.get("events", [])]
        for sample in samples:
            if record := records.get(sample.get("source")):
                record.update(
                    {key: sample[key] for key in ("timestamp_ms", "minute", "game_id") if sample.get(key) is not None}
                )
        for note in [*item.get("hits", []), *item.get("focus_hits", []),
                     *item.get("baseline_hits", []), *item.get("matchup_hits", []),
                     *item.get("build_hits", [])]:
            ident = note["id"]
            records[ident] = {"id": ident, "tool": tool, "title": note["title"], "text": note["text"],
                              "source": note["source"], "patch": note["patch"]}
            aliases[f"{ident} · {note['source']}"] = ident
        for hit in item.get("results", []):
            ident = hit["id"]
            records[ident] = {
                "id": ident,
                "tool": tool,
                "title": hit["title"],
                "text": hit["text"],
                "source": hit["url"],
            }
        for ident, record in records.items():
            catalog.setdefault(ident, record)

    used = {}
    for ref in CITATION.findall(state["answer"]):
        ident = ref if ref in catalog else aliases.get(ref)
        if ident in catalog and ident not in used:
            used[ident] = catalog[ident]
    return list(used.values())
