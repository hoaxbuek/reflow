"""按本局英雄组合读取对位知识，并按 lane 支持假设对位查询与 OP.GG 好对位推荐。"""
import json
import re
from pathlib import Path

from lol_agent.rag import aliases as _aliases
from lol_agent.rag.retrieval import Note, note_positions
from lol_agent.rag.stats_store import list_patch_lines, patch_line_view

MAX_LIMIT = 5
LANE_ORDER = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
LANE_LABELS = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "射手", "UTILITY": "辅助"}


def champions_in_query(query: str) -> list[int]:
    """识别问题中的英雄（外号查外号表，另兼容称号/本名/英文名），返回英雄 ID 列表。"""
    return _aliases.champions_in_text(query)


def _norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _load_champion_labels():
    try:
        payload = json.loads(Path(__file__).with_name("champion_names.json").read_text("utf-8"))
        items = payload.get("champions") or {}
    except (OSError, ValueError):
        items = {}
    id_to_name, id_to_en = {}, {}
    for k, v in items.items():
        if isinstance(v, dict) and v.get("name"):
            cid = int(k)
            title, hero_name = v["name"], v.get("hero_name")
            id_to_name[cid] = f"{title} {hero_name}" if hero_name else title
            id_to_en[cid] = v.get("en", "")
    en_to_id = {_norm_key(en): cid for cid, en in id_to_en.items() if en}
    return id_to_name, id_to_en, en_to_id


_ID_TO_NAME, _ID_TO_EN, _EN_TO_ID = _load_champion_labels()


def _patch_line(version: str | None) -> str | None:
    match = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)*", (version or "").strip())
    return match[1] if match else None


def _lane_in_text(query: str) -> str | None:
    q = (query or "").lower()
    for lane, words in (
        ("UTILITY", ("辅助",)), ("JUNGLE", ("打野",)), ("MIDDLE", ("中单", "中路")),
        ("TOP", ("上单", "上路")), ("BOTTOM", ("射手", "下路")),
    ):
        if any(w in q for w in words):
            return lane
    if re.search(r"(?<![a-z])ad(?:c)?(?![a-z])", q):
        return "BOTTOM"
    return None


def note_lane_tags(note: Note) -> tuple[str, ...]:
    """对位矩阵笔记的位置在 matchup/<LANE>/ ID 前缀（positions 多为 null），其余沿用位置标签口径。"""
    parts = note.id.split("/")
    if len(parts) >= 2 and parts[0] == "matchup" and parts[1] in LANE_ORDER:
        return (parts[1],)
    return tuple(p for p in note_positions(note) if p in LANE_ORDER)


def matchup_entries(notes: list[Note], player_champion_id: int | None,
                    opponent_champion_id: int | None, limit: int = 3, *,
                    patch: str | None = None, lane: str | None = None) -> list[dict]:
    wanted = {int(champion) for champion in (player_champion_id, opponent_champion_id) if champion}
    if not wanted:
        return []
    limit = max(1, min(int(limit), MAX_LIMIT))
    current_patch = _patch_line(patch)
    hits = []
    for note in notes:
        if not (note.champions and not note.id.startswith("mechanics/")
                and wanted.issuperset(note.champions)
                and (note.patch == "general" or (current_patch and _patch_line(note.patch) == current_patch))):
            continue
        if lane:
            tags = note_lane_tags(note)
            if tags and lane not in tags:
                continue
        hits.append(note)
    hits.sort(key=lambda note: (-len(set(note.champions)), note.patch == "general", note.id))
    return [{"id": note.id, "title": note.title, "source": note.source, "text": note.text,
             "patch": note.patch, "champions": list(note.champions)} for note in hits[:limit]]


def resolve_patch_data(provider, version: str | None):
    """按显示版本线找 OP.GG 数据视图（provider 可为 OpggStore 或小字典），无精确线时回退最近版本并给警告。"""
    line = _patch_line(version) or ((version or "").strip() or None)
    display = line
    if line and re.fullmatch(r"\d+\.\d+", line):
        major, minor = line.split(".")
        if 10 <= int(major) <= 19:
            display = f"{int(major) + 10}.{int(minor)}"
    lines = list_patch_lines(provider)
    if not lines:
        return None, None, ""
    if display and display in lines:
        return display, patch_line_view(provider, display), ""

    def key_tuple(k):
        m = re.match(r"(\d+)\.(\d+)", k or "")
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    if display and re.fullmatch(r"\d+\.\d+", display):
        dm, dn = key_tuple(display)
        best = min(lines, key=lambda k: (abs(key_tuple(k)[0] - dm), abs(key_tuple(k)[1] - dn), -key_tuple(k)[0]))
    else:
        best = max(lines, key=key_tuple)
    label = display or version or "未知"
    warn = f"本局版本线 {label} 本地未收录，以下为本地 {best} 版本的 OP.GG 数据（非本局精确补丁）"
    return best, patch_line_view(provider, best), warn


def _champ_name(cid) -> str:
    return _ID_TO_NAME.get(int(cid), str(cid)) if cid is not None else ""


def _champ_en(cid) -> str:
    return _norm_key(_ID_TO_EN.get(int(cid), "")) if cid is not None else ""


def _name_for_en(en: str) -> str:
    cid = _EN_TO_ID.get(_norm_key(en))
    return _ID_TO_NAME.get(cid, en) if cid else en


def _matrix_entry(data, warn: str, lane: str, player_id: int, target_id: int, *,
                  prefix: str, id_prefix: str) -> dict | None:
    player_en, target_en = _champ_en(player_id), _champ_en(target_id)
    st = data.matchup(player_en, lane, target_en)
    if not st:
        return None
    warn_part = f"；注意：{warn}" if warn else ""
    patch_label = data.get_meta_value("patch")
    region, tier_filter = data.get_meta_value("region", ""), data.get_meta_value("tier_filter", "")
    text = (f"{prefix}{_champ_name(player_id)}（{LANE_LABELS[lane]}）对 {_champ_name(target_id)}"
            f"（{LANE_LABELS[lane]}）：{_champ_name(player_id)} 胜率 {st['win_rate']}%"
            f"（{int(st['games'])} 场，{st['reliability']}，OP.GG 标签 {st['label']}）。"
            f"数据版本 {patch_label}（OP.GG {region} {tier_filter} 排位聚合）"
            f"{warn_part}。聚合胜率仅供参考，不代表你的对局细节。")
    return {"id": f"{id_prefix}/{patch_label}/{player_en}-{lane.lower()}-{target_en}",
            "title": f"{LANE_LABELS[lane]}对位胜率：{_champ_name(player_id)} vs {_champ_name(target_id)}",
            "source": f"OP.GG {region} {tier_filter}",
            "text": text, "patch": patch_label, "champions": [player_id, target_id]}


def _build_ref_entry(data, warn: str, lane: str, player_id: int, *, prefix: str, id_prefix: str) -> dict | None:
    player_en = _champ_en(player_id)
    b = data.build_for(player_en, lane)
    if not b:
        return None
    warn_part = f"；注意：{warn}" if warn else ""
    patch_label = data.get_meta_value("patch")
    text = (f"{prefix}{_champ_name(player_id)}（{LANE_LABELS[lane]}）版本出装参照：{b['tier']}，"
            f"胜率 {b['win_rate']}%，符文：{b['runes']}，核心装：{b['build']}，鞋：{b['boots']}，"
            f"加点：{b['skills']}。数据版本 {patch_label}（OP.GG 聚合数据，非本局事实）{warn_part}。")
    return {"id": f"{id_prefix}-build/{patch_label}/{player_en}-{lane.lower()}",
            "title": f"{LANE_LABELS[lane]}出装参照：{_champ_name(player_id)}",
            "source": "OP.GG ranked", "text": text, "patch": patch_label}


def _pair_lane_notes(notes: list[Note], player_id: int, target_id: int, lane: str,
                     *, patch: str | None = None, limit: int = 2) -> list[Note]:
    pair = {player_id, target_id}
    current_patch = _patch_line(patch)
    matches = []
    for note in notes:
        if not (note.champions and not note.id.startswith("mechanics/") and set(note.champions) == pair):
            continue
        if not (note.patch == "general" or (current_patch and _patch_line(note.patch) == current_patch)):
            continue
        tags = note_lane_tags(note)
        if lane in tags or not tags:
            matches.append(note)
    matches.sort(key=lambda note: (note.id.startswith("matchup/"), note.patch == "general", note.id))
    return matches[:limit]


def _candidate_lanes_for_pair(notes: list[Note], patch_map: dict, patch: str | None,
                              player_id: int, target_id: int) -> list[str]:
    _, data, _ = resolve_patch_data(patch_map, patch)
    pair = {player_id, target_id}
    note_lanes = {tags[0] for n in notes if n.champions and set(n.champions) == pair and "-vs-" in n.id
                  for tags in [note_lane_tags(n)] if tags}
    pr = data.roles_for(_champ_en(player_id)) if data else []
    tr = data.roles_for(_champ_en(target_id)) if data else []
    common_role_lanes = [l for l in LANE_ORDER if l in pr and l in tr]
    lanes = [l for l in LANE_ORDER if l in note_lanes or l in common_role_lanes]
    if not lanes:
        lanes = [l for l in LANE_ORDER if l in tr] or list(LANE_ORDER[:2])
    return lanes[:2]


def _hypothetical_hits(notes: list[Note], patch_map: dict, plan: dict, patch: str | None) -> list[dict]:
    player_id, target_id = plan["player_id"], plan["target_id"]
    lane, lane_source = plan.get("lane"), plan.get("lane_source")
    if lane:
        lanes = [lane]
        lane_reason = "按问题指定分路" if lane_source == "question" else "沿用本局已确认的分路"
    else:
        lanes = _candidate_lanes_for_pair(notes, patch_map, patch, player_id, target_id)
        lane_reason = "本局分路未确认，按该对位可能存在的分路分别列出"

    _, data, warn = resolve_patch_data(patch_map, patch)
    prefix = f"【假设对位参考·非本局对位·{lane_reason}】"
    matrices, note_entries, build_entries = [], [], []
    seen_notes = set()
    for l in lanes:
        if data:
            m = _matrix_entry(data, warn, l, player_id, target_id, prefix=prefix, id_prefix="patch-hypo")
            if m:
                matrices.append(m)
            b = _build_ref_entry(data, warn, l, player_id, prefix=prefix, id_prefix="patch-hypo")
            if b:
                build_entries.append(b)
        for note in _pair_lane_notes(notes, player_id, target_id, l, patch=patch, limit=2):
            if note.id in seen_notes:
                continue
            seen_notes.add(note.id)
            note_entries.append(_entry_from_note(
                note, f"【假设对位参考·非本局对位·{LANE_LABELS[l]}分路】"))
    return (matrices + note_entries + build_entries)[:8]


def _recommendation_hits(patch_map, plan: dict, patch: str | None) -> list[dict]:
    _, data, warn = resolve_patch_data(patch_map, patch)
    if data is None:
        return []
    good, limit = plan.get("good", True), max(1, min(int(plan.get("limit", 5)), 10))
    direction = plan.get("direction", "self_opponents")
    player_id, target_id = plan.get("player_id"), plan.get("target_id")
    lane, lane_source = plan.get("lane"), plan.get("lane_source")

    if lane:
        lanes = [lane]
        lane_reason = "按问题指定分路" if lane_source == "question" else "按本局已确认分路"
    else:
        anchor_id = player_id if direction == "self_opponents" else target_id
        hero_roles = data.roles_for(_champ_en(anchor_id))
        lanes = [l for l in LANE_ORDER if l in hero_roles][:3] or list(LANE_ORDER[:2])
        lane_reason = "未指定分路，按该英雄在版本数据中的可能分路分别列出"

    warn_part = f"；注意：{warn}" if warn else ""
    header = (f"【版本对位推荐·非本局事实】以下是对位候选推荐榜，不是本局实际对位。"
              f"分路口径：{lane_reason}。")
    sections = []

    for l in lanes:
        cands = []
        if direction == "self_opponents" and player_id:
            for opp_en, st in data.lane_entries_for_hero(l, _champ_en(player_id)):
                games, wr = int(st["games"]), float(st["win_rate"])
                if games >= 100:
                    cands.append((opp_en, wr, games, st))
        elif direction == "against_target" and target_id:
            for hero_en, st in data.lane_entries_vs_hero(l, _champ_en(target_id)):
                games, wr = int(st["games"]), float(st["win_rate"])
                if games >= 100:
                    cands.append((hero_en, wr, games, st))

        high = [c for c in cands if c[2] >= 200]
        mid = [c for c in cands if 100 <= c[2] < 200]
        high.sort(key=lambda c: c[1], reverse=good)
        mid.sort(key=lambda c: c[1], reverse=good)
        picked = high[:limit]
        if len(picked) < limit:
            picked = picked + mid[:limit - len(picked)]
        if not picked:
            continue

        label_l = LANE_LABELS[l]
        if direction == "self_opponents":
            order_desc = "降序（好打优先）" if good else "升序（难打优先）"
            title = (f"{label_l}（{l}）{_champ_name(player_id)} 的对手列表，"
                     f"按 {_champ_name(player_id)} 胜率{order_desc}：")
            rows = [
                f"- 对手 {_name_for_en(en)}：{_champ_name(player_id)} 对其胜率 {st['win_rate']}%"
                f"（{games} 场，{st['reliability']}，OP.GG 标签 {st['label']}）"
                for en, wr, games, st in picked
            ]
        else:
            order_desc = "降序（好打优先）" if good else "升序"
            title = (f"{label_l}（{l}）对位 {_champ_name(target_id)} 时的可选英雄，"
                     f"按各英雄对 {_champ_name(target_id)} 胜率{order_desc}：")
            rows = [
                f"- 推荐英雄 {_name_for_en(en)}：对 {_champ_name(target_id)} 胜率 {st['win_rate']}%"
                f"（{games} 场，{st['reliability']}，OP.GG 标签 {st['label']}）"
                for en, wr, games, st in picked
            ]
        sections.append(title + "\n" + "\n".join(rows))

    if not sections:
        return []
    patch_label = data.get_meta_value("patch")
    region, tier_filter = data.get_meta_value("region", ""), data.get_meta_value("tier_filter", "")
    footer = (f"\n数据口径：OP.GG {region} {tier_filter} 排位对位聚合，"
              f"数据版本 {patch_label}{warn_part}。默认优先选取 200 场及以上高样本对位，"
              f"不足时补充 100–199 场并已在每行标明可靠性；胜率按数值排序而非按标签分档。"
              f"这是该分路上的候选参考，不代表本局实际对位。")
    anchor_en = _champ_en(player_id if direction == "self_opponents" else target_id)
    entry_id = f"patch-rec/{patch_label}/{direction[:4]}-{anchor_en}-{'-'.join(lanes).lower()}"
    text = header + "\n" + "\n\n".join(sections) + footer
    return [{"id": entry_id, "title": "版本对位胜率推荐（非本局对位）",
             "source": f"OP.GG {region} {tier_filter}",
             "text": text, "patch": patch_label}]


def _lane_pool_hits(notes: list[Note], patch_map: dict, plan: dict, patch: str | None) -> list[dict]:
    player_id = plan["player_id"]
    lane, lane_source = plan.get("lane"), plan.get("lane_source")
    _, data, _ = resolve_patch_data(patch_map, patch)
    if lane:
        lanes = [lane]
        reason = "按问题指定分路" if lane_source == "question" else "按本局已确认分路"
    else:
        hero_roles = data.roles_for(_champ_en(player_id)) if data else []
        lanes = [l for l in LANE_ORDER if l in hero_roles][:3] or list(LANE_ORDER[:2])
        reason = "未指定分路，按该英雄可能分路列出"

    sections = []
    for l in lanes:
        opps = sorted({other for n in notes
                       if n.id.startswith(f"matchup/{l}/") and "-vs-" in n.id and n.champions
                       and player_id in n.champions
                       for other in n.champions if other != player_id})
        if not opps:
            continue
        names = "、".join(_champ_name(c) for c in opps)
        sections.append(f"{LANE_LABELS[l]}（{l}）分路：{_champ_name(player_id)} 在 RAG 对位库中有 {len(opps)} "
                       f"个对手对位参照——{names}。")
    if not sections:
        return []
    text = (f"【分路对位候选池·非本局事实】分路对位候选池（{reason}），列出该分路上可能出现的对位英雄范围，"
            f"不是本局实际对位。\n" + "\n".join(sections))
    return [{"id": f"lane-pool/{_champ_en(player_id)}-{'-'.join(lanes).lower()}",
             "title": f"{_champ_name(player_id)} 分路对位候选池", "source": "RAG 对位库",
             "text": text, "patch": "general", "champions": [player_id]}]


def _entry_from_note(note: Note, text_prefix: str = "") -> dict:
    return {"id": note.id, "title": note.title, "source": note.source,
            "text": f"{text_prefix}{note.text}", "patch": note.patch, "champions": list(note.champions)}


def matchup_query_plan(query: str, *, player_id=None, opponent_id=None, position=None) -> dict | None:
    """判定四类对位场景：本局复盘(None，走原逻辑)、②假设对位、③胜率好对位推荐、④分路对位候选池。"""
    q = (query or "").strip()
    if not q:
        return None
    q_lower = q.lower()
    mentioned = champions_in_query(q)
    # 剔除“而不是奥拉夫/而非奥拉夫”中被明确排除的旧对位，防止把被排除对手当成假设目标。
    excluded_cids = set()
    for seg in re.findall(r"(?:而不是|而非)\s*([^，。,！？]{1,16})", q):
        excluded_cids.update(champions_in_query(seg))
    if excluded_cids:
        mentioned = [cid for cid in mentioned if cid not in excluded_cids]
    lane_q = _lane_in_text(q)

    good_words = ("好对位", "好打", "克制", "优势对位", "好上分")
    bad_words = ("难对位", "难打", "不好打", "劣势对位", "被克制")
    has_good = any(w in q for w in good_words) or "counter" in q_lower
    has_bad = any(w in q for w in bad_words)
    has_rec = any(w in q for w in ("哪些", "什么英雄", "推荐", "谁好打", "谁克制", "谁能打", "用谁", "拿什么"))

    def lane_choice():
        if lane_q:
            return lane_q, "question"
        if position:
            return position, "match"
        return None, "roles"

    # ③ 好对位 / 难对位推荐（OP.GG 胜率排序）
    if (has_good or has_bad) and (has_rec or "好对位" in q or "难对位" in q):
        lane, lane_source = lane_choice()
        good = has_good or not has_bad
        explicit_b = bool(
            re.search(r"(?:对位|对线|打|克制)[^，。,！？]{0,8}(?:用什么|拿什么|什么英雄|哪些英雄|推荐|谁)", q)
            or any(w in q for w in ("谁好打", "谁克制", "谁能打", "什么英雄克制", "哪些英雄克制",
                                    "什么英雄好打", "哪些英雄好打"))
        )
        others = [cid for cid in mentioned if player_id is None or cid != player_id]
        if explicit_b and (others or mentioned):
            target = others[0] if others else mentioned[0]
            return {"kind": "recommendation", "direction": "against_target", "player_id": player_id,
                    "target_id": target, "good": good, "lane": lane, "lane_source": lane_source, "limit": 5}
        anchor = mentioned[0] if mentioned else player_id
        if anchor is not None:
            return {"kind": "recommendation", "direction": "self_opponents", "player_id": anchor,
                    "target_id": opponent_id, "good": good, "lane": lane, "lane_source": lane_source, "limit": 5}

    # ② 假设/其他对位：点名具体对手英雄，并带对位/换对手/怎么办等语境
    cue = (
        "对位" in q
        or "怎么办" in q and ("打" in q or "遇到" in q or "碰到" in q)
        or "怎么打" in q and ("如果" in q or "遇到" in q or "对线" in q or "对位" in q or len(mentioned) >= 2)
        or any(w in q for w in ("换个对手", "换成", "换一个对位", "假如", "如果对"))
    )
    if cue and mentioned:
        if player_id is not None:
            others = [cid for cid in mentioned if cid != player_id]
            if len(others) >= 2 and player_id not in mentioned:
                our_id, target_id = others[0], others[1]
            elif others:
                our_id, target_id = player_id, others[0]
            else:
                our_id = target_id = None
        else:
            our_id = mentioned[0]
            target_id = mentioned[1] if len(mentioned) >= 2 else None
        if our_id is not None and target_id is not None and our_id != target_id:
            lane, lane_source = lane_choice()
            return {"kind": "hypothetical", "player_id": our_id, "target_id": target_id,
                    "lane": lane, "lane_source": lane_source}

    # ④ 这条 lane 有哪些可能的对位（纯候选池枚举）
    pool_cue = any(w in q for w in ("有哪些对位", "对位有哪些", "可能的对位", "哪些对位", "什么对位", "对位池"))
    if pool_cue:
        our_id = player_id or (mentioned[0] if mentioned else None)
        if our_id is not None:
            lane, lane_source = lane_choice()
            return {"kind": "lane_pool", "player_id": our_id, "lane": lane, "lane_source": lane_source}
    return None


def build_matchup_hits(notes: list[Note], patch_map: dict, plan: dict, patch: str | None = None) -> list[dict]:
    kind = plan.get("kind")
    if kind == "hypothetical":
        return _hypothetical_hits(notes, patch_map, plan, patch)
    if kind == "recommendation":
        return _recommendation_hits(patch_map, plan, patch)
    if kind == "lane_pool":
        return _lane_pool_hits(notes, patch_map, plan, patch)
    return []
