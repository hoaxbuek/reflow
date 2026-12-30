"""101 海克斯大乱斗（KIWI / 海斗）离线快照意图识别与确定性文本组装（读 stats.sqlite3 海克斯表）。

原则：
- 101 给的是版本聚合胜率/收益/样本统计推荐，文案明确标“非本局已选强化事实”，绝不冒充玩家本局实际选了什么。
- 场次数原整数展示防低样本误导；稀有度以官方 kiwi_augments.json 的 level 字段为准。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from lol_agent.rag import lol101 as lol101_base
from lol_agent.rag.matchup import champions_in_query

SOURCE_NAME = "101数据站·海克斯大乱斗"
SOURCE_URL = "https://101.qq.com/#/rankings/hextech"
LEVEL_LABELS = {"kPrismatic": "棱彩", "kGold": "黄金", "kSilver": "白银"}
INT_RARITY_LABELS = {"1": "白银", "2": "黄金", "3": "棱彩"}
LABEL_TO_LEVEL = {"棱彩": "kPrismatic", "白银": "kSilver", "黄金": "kGold"}


@lru_cache(maxsize=2)
def _champion_maps() -> tuple[dict[int, str], dict[int, str]]:
    path = Path(__file__).with_name("champion_names.json")
    data = json.loads(path.read_text("utf-8")).get("champions", {})
    full, short = {}, {}
    for cid, meta in data.items():
        title, hero_name = meta.get("name", ""), meta.get("hero_name", "")
        full[int(cid)] = f"{title} {hero_name}" if title and hero_name else (hero_name or title)
        short[int(cid)] = hero_name or title
    return full, short


def _champ_full(cid: int) -> str:
    return _champion_maps()[0].get(cid, f"英雄{cid}")


def _champ_short(cid: int) -> str:
    return _champ_short_map().get(cid, f"英雄{cid}")


@lru_cache(maxsize=2)
def _champ_short_map() -> dict[int, str]:
    return _champion_maps()[1]


def resolve_hex_version(store, game_version: str | None) -> tuple[str, str]:
    vers = store.available_versions() if store is not None else []
    if not vers:
        return "", "本地尚未拉取 101 海克斯快照"
    return lol101_base._pick_version(vers, game_version)


def _level_of(aid, aug_dict: dict, rarity_int=None) -> str:
    lv = (aug_dict.get(str(aid)) or {}).get("level") or ""
    if lv in LEVEL_LABELS:
        return lv
    label = INT_RARITY_LABELS.get(str(rarity_int or ""))
    return LABEL_TO_LEVEL.get(label, "kGold")


def _level_cn(lv: str, rarity_int=None) -> str:
    return LEVEL_LABELS.get(lv) or INT_RARITY_LABELS.get(str(rarity_int or ""), "特殊")


def _fmt_row(r: dict) -> str:
    return f"{r['name']} 胜率{r['winrate']}%（{_int_str(r['sample'])} 场，lift {r['lift']}）"


def _int_str(v) -> str:
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return str(v or "0")


def _fit(header: str, parts: list[str], footer: str, max_chars: int = 580) -> str:
    out = header
    for p in parts:
        if not p:
            continue
        if len(out) + 1 + len(p) + len(footer) <= max_chars:
            out += "\n" + p
    return out + footer


def _footer(ver: str, meta: dict, warn: str = "") -> str:
    w = f"；注意：{warn}" if warn else ""
    dt = meta.get("dtstatdate") or ""
    dt_part = f"，数据日期 {dt}" if dt else ""
    return f"\n来源：{SOURCE_NAME} {ver} 版本聚合{dt_part}，为版本统计推荐，非本局已选强化事实{w}。"


def _card(cid: str, title: str, ver: str, text: str) -> dict:
    return {"id": f"lol101-hex/{ver}/{cid}", "title": title, "source": SOURCE_URL, "patch": ver, "text": text}


def find_augment_in_text(query: str, meta: dict) -> int | None:
    """按字典中文名在问题里找被点名的强化（长名优先防子串误配）。"""
    aug = meta.get("augments") or {}
    hits = []
    for aid, info in aug.items():
        name = info.get("name_cn") or ""
        if len(name) >= 2 and name in query:
            hits.append((len(name), aid))
    if not hits:
        return None
    hits.sort(reverse=True)
    return int(hits[0][1])


def format_hero_augment_card(store, ver: str, champion_id: int, warn: str = "") -> dict:
    meta = store.get_meta(ver)
    aug_dict = meta.get("augments") or {}
    raw_rows = store.get_hero_augment_rows(ver, champion_id)
    # 官方默认排序口径为 rank（适配综合收益排序），组内按官方 rank 顺序取
    rows = sorted(raw_rows, key=lambda r: int(r.get("rank") or 9999))

    def to_view(r):
        aid = r["id"]
        info = aug_dict.get(str(aid)) or {}
        return {"aid": aid, "name": info.get("name_cn") or f"强化{aid}",
                "lv": _level_of(aid, aug_dict, r.get("rarity")),
                "winrate": r.get("winrate"), "sample": r.get("sample"), "lift": r.get("lift")}

    views = [to_view(r) for r in rows]
    header = (f"【101海克斯强化推荐·版本聚合非本局已选】{_champ_full(champion_id)}（{ver}）"
              "官方适配强化排行（按 lift 收益口径）：")
    parts = []
    for lv, label in (("kPrismatic", "棱彩"), ("kGold", "黄金"), ("kSilver", "白银")):
        tier_rows = [v for v in views if v["lv"] == lv][:3]
        if tier_rows:
            parts.append(f"{label}档 Top{len(tier_rows)}：" + "；".join(_fmt_row(v) for v in tier_rows) + "。")
    top_overall = views[:4]
    if top_overall:
        parts.append("不限档综合前四：" + "；".join(_fmt_row(v) for v in top_overall) + "。")
    text = _fit(header, parts, _footer(ver, meta, warn), max_chars=580)
    return _card(f"aug/{champion_id}", f"101海克斯强化推荐：{_champ_short(champion_id)}（{ver}）", ver, text)


def format_augment_detail_card(store, ver: str, augment_id: int, warn: str = "", focus: str = "") -> dict:
    meta = store.get_meta(ver)
    aug_dict = meta.get("augments") or {}
    info = aug_dict.get(str(augment_id)) or {}
    name = info.get("name_cn") or f"强化{augment_id}"
    tip = (info.get("tooltip") or "").strip()
    if len(tip) > 60:
        cut = tip.find("。", 15)
        tip = tip[:cut + 1] if 0 < cut <= 60 else tip[:60]
    lv_label = _level_cn(_level_of(augment_id, aug_dict), None)
    header = f"【101海克斯强化详情·版本聚合非本局已选】{name}（{lv_label}档）：{tip}"

    rank_rows = [r for r in store.list_augment_rank(ver) if int(r.get("id") or 0) == augment_id]
    overview = ""
    if rank_rows:
        r = rank_rows[0]
        overview = f"整体胜率 {r['winrate']}%（{_int_str(r['sample'])} 场，选取率 {r['pickrate']}%）。"

    timing = store.get_augment_timing(ver, augment_id)
    timing_txt = ""
    if timing:
        timing_txt = "拿取轮次：" + "；".join(
            f"第 {t['stage']} 轮 {t['recommend']}（{t['tier']}级 {t['winrate']}%）"
            for t in timing[:4]) + "。"

    heroes = store.get_augment_heroes(ver, augment_id, limit=3)
    hero_txt = ""
    if heroes:
        hero_txt = "相对最适配英雄：" + "；".join(
            f"{_champ_short(int(h['id']))} 胜率{h['winrate']}%（lift {h['lift']}）" for h in heroes) + "。"

    syn = store.get_augment_synergy(ver, augment_id, limit=3)
    syn_txt = ""
    if syn:
        syn_txt = "高协同搭配：" + "；".join(
            f"{(aug_dict.get(str(s['id'])) or {}).get('name_cn') or s['id']} "
            f"组合胜率{s['winrate']}%（lift {s['lift']}）"
            for s in syn) + "。"

    # 按用户问题焦点排段落优先级，避免最关心的段落被长度预算挤出
    if any(w in focus for w in ("配什么", "协同", "组合", "一起拿", "搭配")):
        ordered = [syn_txt, timing_txt, hero_txt, overview]
    elif any(w in focus for w in ("轮", "时机", "第几")):
        ordered = [timing_txt, overview, syn_txt, hero_txt]
    elif any(w in focus for w in ("适配谁", "给谁", "哪些英雄", "适合谁")):
        ordered = [hero_txt, timing_txt, syn_txt, overview]
    else:
        ordered = [overview, timing_txt, syn_txt, hero_txt]
    text = _fit(header, ordered, _footer(ver, meta, warn), max_chars=640)
    return _card(f"aug-detail/{augment_id}", f"101海克斯强化详情：{name}（{ver}）", ver, text)


def format_hero_build_card(store, ver: str, champion_id: int, warn: str = "") -> dict:
    meta = store.get_meta(ver)
    items = meta.get("items") or {}
    spells = meta.get("spells") or {}

    def item_names(id_str: str) -> str:
        return "+".join(items.get(str(s).strip(), f"装备{s}") for s in str(id_str).split(",") if s.strip())

    def spell_names(id_str: str) -> str:
        return "+".join(spells.get(str(s).strip(), f"技能{s}") for s in str(id_str).split(",") if s.strip())

    b = store.get_hero_detail(ver, champion_id, "build")
    sp = store.get_hero_detail(ver, champion_id, "spell")
    header = f"【101海克斯出装与技能·版本聚合非本局事实】{_champ_full(champion_id)}（海克斯大乱斗 {ver}）："
    parts = []
    triples = b.get("triples") or []
    if triples:
        parts.append("核心三件套组合：" + "；".join(
            f"{item_names(t['id'])}（胜率 {t['winrate']}%，选取 {t['pickrate']}%，{_int_str(t['sample'])} 场）"
            for t in triples[:3]) + "。")
    shoes = b.get("shoes") or []
    if shoes:
        parts.append("鞋子：" + "；".join(
            f"{item_names(s['id'])}（胜率 {s['winrate']}%，{_int_str(s['sample'])} 场）" for s in shoes[:3]) + "。")
    spells_rows = sp if isinstance(sp, list) else []
    if spells_rows:
        sp_lines = []
        for s in spells_rows[:4]:
            tag = "（低样本参考）" if int(float(s.get("sample") or 0)) < 10000 else ""
            sp_lines.append(f"{spell_names(s['id'])}（胜率 {s['winrate']}%，{_int_str(s['sample'])} 场）{tag}")
        parts.append("召唤师技能组合：" + "；".join(sp_lines) + "。")
    text = _fit(header, parts, _footer(ver, meta, warn), max_chars=560)
    return _card(f"build/{champion_id}", f"101海克斯出装技能：{_champ_short(champion_id)}（{ver}）", ver, text)


def format_relation_card(store, ver: str, champion_id: int, warn: str = "") -> dict:
    meta = store.get_meta(ver)
    rel = store.get_hero_detail(ver, champion_id, "relation")
    header = f"【101海克斯队友与克制·版本聚合非本局事实】{_champ_full(champion_id)}（海克斯大乱斗 {ver}）："

    def fmt_list(rows):
        return "；".join(f"{_champ_short(int(r['id']))}（胜率 {r['winrate']}%，{_int_str(r['sample'])} 场）"
                        for r in (rows or [])[:3])

    parts = [
        ("最佳搭档 Top3：" + fmt_list(rel.get("ally"))) if rel.get("ally") else "",
        ("我克制的对手（我方胜率高于平均）：" + fmt_list(rel.get("counter"))) if rel.get("counter") else "",
        (("我被克制的对手（我方胜率偏低需避战/拉扯）：" + fmt_list(rel.get("countered")))
          if rel.get("countered") else ""),
    ]
    text = _fit(header, parts, _footer(ver, meta, warn), max_chars=540)
    return _card(f"relation/{champion_id}", f"101海克斯搭配与克制：{_champ_short(champion_id)}（{ver}）", ver, text)


def format_hex_hero_rank_card(store, ver: str, *, top_n: int = 10,
                              focus_champion_id: int | None = None, warn: str = "") -> dict:
    meta = store.get_meta(ver)
    rows = store.list_hero_rank(ver)
    lines = []
    if focus_champion_id:
        hit = next((r for r in rows if int(r["id"]) == focus_champion_id), None)
        if hit:
            lines.append(f"指定英雄：{_champ_full(focus_champion_id)} 当前海克斯榜第 {hit['rank']} 名"
                         f"（{hit['tier']}级，胜率 {hit['winrate']}%，选取率 {hit['pickrate']}%，胜场 {hit['wins']}）")
    header = f"【101海克斯英雄强度榜·版本聚合非本局事实】海克斯大乱斗 {ver} 版本强度前 {min(top_n, len(rows))} 名："
    body = [f"{r['rank']}. {_champ_short(int(r['id']))}（{r['tier']}级）胜率 {r['winrate']}%、选取率 {r['pickrate']}%"
            for r in rows[:top_n]]
    text = _fit(header, lines + body, _footer(ver, meta, warn), max_chars=560)
    return _card(f"hero-rank/{focus_champion_id or 'all'}", f"101海克斯英雄强度榜（{ver}）", ver, text)


def format_augment_rank_card(store, ver: str, *, level: str | None = None, top_n: int = 10, warn: str = "") -> dict:
    meta = store.get_meta(ver)
    aug_dict = meta.get("augments") or {}
    rows = store.list_augment_rank(ver)
    if level:
        rows = [r for r in rows if _level_of(r["id"], aug_dict, r.get("rarity")) == level]
    # 按胜率从高到低排列（文本明确写清按胜率排序，不冒充默认 lift 序）
    rows = sorted(rows, key=lambda r: -float(r.get("winrate") or 0.0))[:top_n]
    label = LEVEL_LABELS.get(level, "") if level else ""
    header = (f"【101海克斯强化胜率榜·版本聚合非本局事实】{label}强化按胜率从高到低前 {len(rows)} 名"
              f"（海克斯大乱斗 {ver}）：")
    body = "；".join(
        f"{i+1}. {(aug_dict.get(str(r['id'])) or {}).get('name_cn', r['id'])} "
        f"胜率{r['winrate']}%（{_int_str(r['sample'])} 场）"
        for i, r in enumerate(rows)) + "。"
    text = _fit(header, [body], _footer(ver, meta, warn), max_chars=560)
    return _card(f"aug-rank/{level or 'all'}", f"101海克斯强化胜率榜（{ver}）", ver, text)


def _is_method_or_scope_question(q: str) -> bool:
    if "强化普攻" in q or "插眼" in q:
        return True
    # 复盘/核对/归因/分析判断类属于方法笔记职责，不交给数值推荐卡替换。
    method_words = (
        "复盘", "核对", "归因", "怎么写", "写报告", "边界", "覆盖率", "事实和猜测", "快照", "对不上",
        "怎么判断", "怎么对比", "怎么分析", "看什么", "怎么办", "怎么区分", "怎么处理", "没读到",
        "未读到", "没核对", "未核对", "秒数", "进场该看", "为什么", "为啥",
    )
    return any(w in q for w in method_words)


def is_hex_query(query: str, *, is_hex_mode: bool = False, has_non_hex_match: bool = False) -> bool:
    """纯词面海克斯数值推荐意图判断（不查库）。带非海克斯本局或复盘方法题一律交回原路由。"""
    q = (query or "").strip()
    if not q or has_non_hex_match or _is_method_or_scope_question(q):
        return False
    # “海克斯”字样本身不单独触发数值卡，必须同时带明确数值/选卡推荐意图。
    rec_words = (
        "拿什么", "选什么", "怎么选", "选哪个", "怎么拿", "哪个好", "哪些强", "胜率", "排行",
        "强度榜", "英雄榜", "胜率榜", "出装", "三件套", "鞋子", "流派", "搭配什么", "配什么",
        "推荐", "榜单", "梯度", "t0",
    )
    has_rec_word = any(w.lower() in q.lower() for w in rec_words)
    reinforce_ctx = ("强化" in q or "海克斯" in q or "海斗" in q) and has_rec_word
    data_topic_hex = is_hex_mode and has_rec_word and any(
        w in q for w in ("强化", "出装", "装备", "符文", "英雄", "流派", "召唤")
    )
    rel_words = ("搭档", "怕谁", "怕哪个", "被谁克制", "被谁克", "克制谁", "谁克制我", "队友搭配", "配什么队友")
    has_rel_word = any(w in q for w in rel_words)
    rel_ctx = has_rel_word and (is_hex_mode or any(w in q for w in ("海克斯", "海斗")))
    return bool(reinforce_ctx or data_topic_hex or rel_ctx)


def build_hex_hits(store, match, query: str, mode_info: dict | None = None) -> dict | None:
    """识别海克斯数据类提问并组装 1~2 张精炼卡；不匹配或本地无快照时返回 None 交回常规检索。"""
    q = (query or "").strip()
    if not q or store is None:
        return None
    is_hex_mode = bool(mode_info and (mode_info.get("library") == "aram_mayhem" or mode_info.get("queue_id") == 2400))
    if match is not None and not is_hex_mode:
        return None
    has_non_hex = match is not None and not is_hex_mode
    if not store.available_versions():
        return None

    ver, warn = resolve_hex_version(store, match.patch if match else "16.24")
    if not ver:
        return None
    meta = store.get_meta(ver)
    if not meta:
        return None
    aug_specific = find_augment_in_text(q, meta)
    if not is_hex_query(q, is_hex_mode=is_hex_mode, has_non_hex_match=has_non_hex):
        aug_ctx = any(w in q for w in ("轮", "拿", "选", "配", "值得", "协同", "适配", "第几", "时机", "适合"))
        if not (aug_specific is not None and aug_ctx and not _is_method_or_scope_question(q)
                and (match is None or is_hex_mode)):
            return None
    mentioned = champions_in_query(q)
    focus_champ = mentioned[0] if mentioned else (
        match.player_champion_id if match and match.player_champion_id else None)
    build_kw = any(w in q for w in ("出装", "装备", "三件套", "鞋子", "召唤师技能", "带什么技能", "技能搭配"))
    rel_kw = any(w in q for w in ("搭档", "怕谁", "怕哪个", "被克制", "被谁克", "克制谁", "谁克制我", "和谁配"))
    hero_rank_kw = any(w in q for w in ("英雄榜", "强度榜", "英雄排行", "最强英雄", "谁厉害", "哪些英雄厉害"))

    cards = []
    if aug_specific is not None:
        cards.append(format_augment_detail_card(store, ver, aug_specific, warn, focus=q))
    if build_kw and focus_champ:
        cards.append(format_hero_build_card(store, ver, focus_champ, warn))
        if "强化" in q and len(cards) < 2:
            cards.append(format_hero_augment_card(store, ver, focus_champ, warn))
    if rel_kw and focus_champ and len(cards) < 2:
        cards.append(format_relation_card(store, ver, focus_champ, warn))
    if not cards and hero_rank_kw:
        cards.append(format_hex_hero_rank_card(store, ver, top_n=10,
                                              focus_champion_id=focus_champ if mentioned else None, warn=warn))
    if not cards and any(w in q for w in ("强化榜", "强化胜率", "所有强化", "强化排行", "最强强化")) and not mentioned:
        level = next((lv for word, lv in LABEL_TO_LEVEL.items() if word in q), None)
        cards.append(format_augment_rank_card(store, ver, level=level, top_n=10, warn=warn))
    elif not cards and focus_champ:
        # 可能点名了两个英雄做强化对比：最多取 2 人各一张卡
        heroes_to_use = mentioned[:2] if mentioned else [focus_champ]
        for cid in heroes_to_use:
            cards.append(format_hero_augment_card(store, ver, cid, warn))
    elif not cards:
        cards.append(format_augment_rank_card(store, ver, top_n=10, warn=warn))

    cards = cards[:2]
    if not cards:
        return None
    retrieval = {
        "query": q[:2000], "mode": "sqlite-exact", "hex101": True, "hex101_version": ver,
        "knowledge_base": (
            f"mode/{mode_info['library']}" if is_hex_mode and mode_info and mode_info.get("library") else "101/hex101"
        ),
    }
    if warn:
        retrieval["version_warning"] = warn
    out = {
        "hits": [],
        "matchup_hits": cards,
        "matchup_focus": True,
        "retrieval": retrieval,
        "knowledge_base_label": "101海克斯大乱斗官方聚合数据",
    }
    if mode_info:
        out["game_mode"] = mode_info
    return out
