import re
from collections.abc import Collection
from decimal import Decimal
from unicodedata import normalize

from lol_agent.features.review.context import evidence_refs


CITATION = re.compile(r"\[([^\[\]\n]+)\]")
_DIGITS = {letter: value for value, letter in enumerate("零一二三四五六七八九")}
_DIGITS.update({"〇": 0, "两": 2})
_CHINESE_PLACES = {"十": 10, "百": 100, "千": 1000}
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])(?:[+\-−负]\s*)?(?:\d+(?:,\d{3})*(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)")
_UNIT = re.compile(r"\s*(金[币幣]|点经济|分钟|秒钟?|补刀|刀|个等级|级|次|点伤害|个百分点|%)")
_METRIC = re.compile(r"(累计金币|累计经济|总金币|总经济|本局经济|可用金币|金币|经济|线上补刀|野区补刀|补刀|等级|英雄伤害|伤害)\s*(?:是|为|有|[:：])?\s*$")
_DIRECTION = re.compile(r"(领先|落后|少于|多于|多了|少了|(?<!至)少|(?<!至)多|经济差|金币差|补刀差|差额|差)\s*(?:是|为|[:：])?\s*$")
_METRIC_UNITS = {
    **dict.fromkeys(("金币", "金幣", "点经济", "经济", "累计金币", "累计经济", "总金币", "总经济", "本局经济"), "gold"),
    "可用金币": "current_gold",
    **dict.fromkeys(("补刀", "刀", "线上补刀", "野区补刀"), "cs"),
    **dict.fromkeys(("等级", "个等级", "级"), "level"),
    **dict.fromkeys(("秒", "秒钟"), "second"),
    **dict.fromkeys(("伤害", "英雄伤害", "点伤害"), "damage"),
}
EVIDENCE_TITLES = {
    "lane_gold": "对局分钟快照",
    "gold_change_between": "经济区间端点",
    "gold_swings": "对局经济时间线",
    "list_match_events": "对局事件",
    "replay_timeline": "回放时间线",
    "get_training_progress": "训练对局快照",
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


def _quantities(text: str):
    text = normalize("NFKC", CITATION.sub("", text))
    for number in _NUMBER.finditer(text):
        left = text[max(0, number.start() - 28):number.start()]
        suffix = _UNIT.match(text, number.end())
        direction = _DIRECTION.search(left)
        label = _METRIC.search(left[:direction.start()] if direction else left)
        word = direction[1] if direction else ""
        gap_unit = {"经济差": "gold", "金币差": "gold", "补刀差": "cs"}.get(word)
        metric = label[1] if label else gap_unit
        unit = _METRIC_UNITS.get(metric, metric)
        suffix_unit = _METRIC_UNITS.get(suffix[1], suffix[1]) if suffix else None
        if unit and suffix_unit and unit != suffix_unit and (unit, suffix_unit) != ("current_gold", "gold"):
            yield unit, "contradiction", _decimal(number[0])
            continue
        unit = unit or suffix_unit
        if unit is None:
            continue
        raw = number[0]
        value = _decimal(raw)
        if word in {"落后", "少于", "少了", "少"}:
            value = -abs(value)
        elif word in {"领先", "多于", "多了", "多"} and value < 0:
            # Contradictory sign and wording cannot establish a fact.
            yield unit, "contradiction", value
            continue
        comparison = "value"
        if direction:
            comparison = "gap" if word in {"经济差", "金币差", "补刀差", "差额", "差"} and raw[0] not in "+-−负" else "delta"
        yield unit, comparison, value


def grounded_quantities(text: str, sources: dict[str, str], refs: Collection[str]) -> bool:
    """Require each stated quantity to match a cited metric, unit and direction."""
    known = {fact for ref in refs for fact in _quantities(sources[ref]) if fact[1] != "contradiction"}
    known.update((unit, "gap", abs(value)) for unit, kind, value in tuple(known) if kind == "delta")
    return all(fact in known for fact in _quantities(text))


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
        if match and tool not in {"calculate", "search_web", "get_training_progress"}:
            for record in records.values():
                record.update(match_id=match["match_id"], server=match["server"])
        if source := item.get("source"):
            records[source].update({key: item[key] for key in ("timestamp_ms", "window", "largest") if key in item})
            if tool == "lane_gold":
                records[source]["minute"] = request["minute"]
        context = item.get("context") or {}
        if ref := context.get("source"):
            records[ref]["title"] = f"{context['position_label']}赛后数据"
        if visual := item.get("visual_source"):
            records[visual]["title"] = "回放画面观察"
            if clip := state.get("replay_clip"):
                records[visual]["window"] = {key: clip[key] for key in ("start_ms", "end_ms")}
        if tool == "replay_timeline":
            for record in records.values():
                record["replay_refs"] = list(request.get("replay_refs", []))
        if tool == "get_training_progress":
            baseline = (item.get("goal") or {}).get("baseline")
            samples = ([baseline] if baseline else []) + item.get("matches", [])
        else:
            samples = [*item.get("endpoints", []), *item.get("events", [])]
        for sample in samples:
            if record := records.get(sample.get("source")):
                record.update({key: sample[key] for key in ("timestamp_ms", "minute", "game_id") if sample.get(key) is not None})
        for note in [*item.get("hits", []), *item.get("focus_hits", [])]:
            ident = note["id"]
            records[ident] = {"id": ident, "tool": tool, "title": note["title"], "text": note["text"],
                              "source": note["source"], "patch": note["patch"]}
            aliases[f"{ident} · {note['source']}"] = ident
        for hit in item.get("results", []):
            ident = hit["id"]
            records[ident] = {"id": ident, "tool": tool, "title": hit["title"], "text": hit["text"], "source": hit["url"]}
        for ident, record in records.items():
            catalog.setdefault(ident, record)

    used = {}
    for ref in CITATION.findall(state["answer"]):
        ident = ref if ref in catalog else aliases.get(ref)
        if ident in catalog and ident not in used:
            used[ident] = catalog[ident]
    return list(used.values())
