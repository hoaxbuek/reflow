"""游戏内实体外号查表：统一读取 game_aliases.json，支持英雄识别、按类别精确查表、句中实体识别与安全检索词扩展。"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

TABLE_PATH = Path(__file__).with_name("game_aliases.json")

# 常见装备后缀：紧跟在称号/外号后说明用户在说装备而非英雄（如 大天使之杖）。
_ITEM_TAIL = re.compile(r"^(?:之杖|之拥|之刃|之戒|之书|之甲|之盾|之靴|护手)")

# 单字英雄名防日常词误配：只排除特定组成字的邻接，不影响「霞怎么打」「对位洛」「中单打劫」等正常问法。
_SINGLE_PREV_FORBID = {
    "霞": set("晚霞彩云烟"),
    "烬": set("灰燃余烧"),
    "易": set("容交简不贸变平轻"),
    "劫": set(),
}
_SINGLE_NEXT_FORBID = {
    "洛": set("阳伦基"),
    "蔚": set("蓝然"),
    "易": set("外经如"),
    "霞": set("光"),
}
# 自动扩展检索词时，外号后紧跟的字若会拼成英雄名（如「破败王」是佛耶戈）则不做装备扩展。
_EXPAND_NEXT_BLOCK = {"破败": set("王")}


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "\u4e00" <= ch <= "\u9fff"


@lru_cache(maxsize=4)
def _cached_index(table_str: str):
    data = json.loads(Path(table_str).read_text("utf-8"))
    entries = data.get("entries") or []
    by_type: dict[str, list[dict]] = defaultdict(list)
    exact_by_type: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))

    for e in entries:
        t = e["type"]
        by_type[t].append(e)
        keys = [e["name"], *e.get("aliases", [])]
        if t == "champion":
            keys += [e.get("hero_name"), e.get("en")]
            if e.get("hero_name"):
                keys.append(f"{e['name']} {e['hero_name']}")
        for k in keys:
            if isinstance(k, str) and k.strip():
                exact_by_type[t][k.strip().lower()].append(e)

    champ_patterns = _build_patterns(exact_by_type.get("champion", {}), champ_entry=True)
    expand_patterns = []
    for t in ("item", "spell"):
        for e in by_type.get(t, []):
            if not e.get("expand"):
                continue
            for a in e.get("aliases", []):
                expand_patterns.append((a.lower(), e, a.lower().isascii(), e["name"]))
    expand_patterns.sort(key=lambda item: -len(item[0]))
    return by_type, exact_by_type, champ_patterns, tuple(expand_patterns)


def _build_patterns(exact_map: dict[str, list[dict]], champ_entry: bool):
    rows = []
    for norm, ents in exact_map.items():
        for e in ents:
            rows.append((norm, e))
    rows.sort(key=lambda item: -len(item[0]))
    if champ_entry:
        return tuple((alias, e["id"], alias.isascii()) for alias, e in rows)
    return tuple(rows)


def _table() -> str:
    return str(TABLE_PATH)


def lookup_entities(text: str, entity_type: str | None = None) -> list[dict]:
    """精确查表：输入外号/简称/官方名（整串匹配），返回实体记录列表；跨类别同名时按 type 过滤或全返回。"""
    _, exact_by_type, _, _ = _cached_index(_table())
    norm = (text or "").strip().lower()
    if not norm:
        return []
    types = [entity_type] if entity_type else list(exact_by_type.keys())
    out = []
    seen = set()
    for t in types:
        for e in exact_by_type.get(t, {}).get(norm, []):
            key = (t, e["id"])
            if key not in seen:
                seen.add(key)
                out.append(e)
    return out


def resolve_alias(text: str, *, entity_type: str = "champion") -> int | None:
    """便捷精确查表：默认查英雄外号返回英雄数字 ID，未收录返回 None。"""
    ents = [e for e in lookup_entities(text, entity_type=entity_type) if isinstance(e.get("id"), int)]
    return ents[0]["id"] if ents else None


def _single_char_ok(ch: str, text: str, start: int, end: int) -> bool:
    prev = text[start - 1] if start > 0 else ""
    nxt = text[end] if end < len(text) else ""
    if ch in _SINGLE_PREV_FORBID and prev in _SINGLE_PREV_FORBID[ch]:
        return False
    if ch in _SINGLE_NEXT_FORBID and nxt in _SINGLE_NEXT_FORBID[ch]:
        return False
    if ch not in _SINGLE_PREV_FORBID and ch not in _SINGLE_NEXT_FORBID:
        return not (_is_cjk(prev) and _is_cjk(nxt))
    return True


def _scan_spans(q: str, patterns):
    """长词优先匹配互不重叠的区间，返回 [(start, end, payload)] 按位置升序。"""
    occupied = []
    found = []
    for alias, payload, is_ascii in patterns:
        spans = []
        if is_ascii:
            for m in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", q):
                spans.append((m.start(), m.end()))
        else:
            start = q.find(alias)
            while start >= 0:
                end = start + len(alias)
                if not _ITEM_TAIL.match(q[end:end + 3]):
                    if len(alias) > 1 or _single_char_ok(alias, q, start, end):
                        spans.append((start, end))
                start = q.find(alias, start + 1)
        for start, end in spans:
            if any(start < b and end > a for a, b in occupied):
                continue
            occupied.append((start, end))
            found.append((start, end, payload))
    found.sort(key=lambda item: item[0])
    return found


def champions_in_text(text: str) -> list[int]:
    """只识别英雄类别（外号来自总表 champion 部分 + 称号/本名/英文名），不混入野怪营地外号。"""
    _, _, champ_patterns, _ = _cached_index(_table())
    ordered = []
    for _, _, cid in _scan_spans((text or "").lower(), champ_patterns):
        if cid not in ordered:
            ordered.append(cid)
    return ordered


def entities_in_text(text: str, entity_types: tuple[str, ...] | list[str] | None = None) -> list[dict]:
    """通用句中实体识别：按类型子集与长词优先占位匹配，每条结果附带 matched 命中的词面。"""
    _, exact_by_type, _, _ = _cached_index(_table())
    types = list(entity_types) if entity_types else list(exact_by_type.keys())
    patterns = []
    for t in types:
        for norm, ents in exact_by_type.get(t, {}).items():
            for e in ents:
                patterns.append((norm, e, norm.isascii()))
    patterns.sort(key=lambda item: -len(item[0]))
    out = []
    for start, end, e in _scan_spans((text or "").lower(), patterns):
        out.append({**e, "matched": (text or "")[start:end]})
    return out


def expand_search_query(query: str) -> tuple[str, list[dict]]:
    """为明确的装备/召唤师技能外号附加官方中文名（不改用户原句），返回 (扩展后查询, 扩展记录)。"""
    q = (query or "").strip()
    if not q:
        return query, []
    _, _, _, expand_patterns = _cached_index(_table())
    additions = []
    seen_official = set()
    for alias, e, _, _ in expand_patterns:
        if len(additions) >= 5:
            break
        official = e["name"]
        if official.lower() in q.lower() or official in seen_official:
            continue
        for start, end in _iter_alias_positions(q.lower(), alias):
            if _ITEM_TAIL.match(q[end:end + 3]):
                continue
            if q[end:end + 1] in _EXPAND_NEXT_BLOCK.get(alias, set()):
                continue
            rec = {"type": e["type"], "id": e["id"], "name": official, "matched": q[start:end]}
            additions.append((start, official, rec))
            break
    additions.sort(key=lambda item: item[0])
    unique = []
    seen = set()
    for _, official, rec in additions:
        if official in seen:
            continue
        seen.add(official)
        unique.append((official, rec))
        seen_official.add(official)
        if len(unique) >= 5:
            break
    if not unique:
        return query, []
    return f"{q} {' '.join(o for o, _ in unique)}", [rec for _, rec in unique]


def _iter_alias_positions(q: str, alias: str):
    if alias.isascii():
        return [(m.start(), m.end()) for m in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", q)]
    out = []
    start = q.find(alias)
    while start >= 0:
        out.append((start, start + len(alias)))
        start = q.find(alias, start + 1)
    return out
