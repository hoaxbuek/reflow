"""海克斯（符文）大乱斗「本局已选强化」面板数据组装。

事实分层：
- 已选强化列表来自 LCU 赛后 stats.playerAugment1~6（官方本局事实，顺序即选取顺序）。
- 名称/稀有度参考客户端 cherry-augments.json 与 101 字典；描述来自 101 tooltip（LCU summaryDescription 为空）。
- 胜率/lift/场次数/tier 来自 101 数据站版本聚合统计（优先本英雄持有口径，缺失回退全英雄口径），非本局实时胜率。
"""
from __future__ import annotations

from urllib.parse import quote

from lol_agent.domain.review import Match
from lol_agent.rag import hex101

RARITY_CLASS = {"kPrismatic": "prismatic", "kGold": "gold", "kSilver": "silver"}


def is_hex_mayhem_match(match: Match | None) -> bool:
    if match is None:
        return False
    return match.queue_id == 2400 or match.game_mode == "KIWI"


def _clean_cn_name(raw: str | None) -> str:
    name = (raw or "").strip()
    if not name or "_" in name:
        return ""
    return name if any("一" <= ch <= "鿿" for ch in name) else ""


def _icon_url(raw_path: str | None) -> str:
    path = (raw_path or "").strip()
    if not path.startswith("/lol-game-data/assets/") or not path.lower().endswith(".png") or ".." in path:
        return ""
    return f"/client/augments/icon?path={quote(path, safe='')}"


def _num(value, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _stats_for(aid: int, champion_id: int | None, hero_map: dict, rank_by_id: dict) -> dict | None:
    if champion_id:
        row = hero_map.get((int(champion_id), aid))
        if row and _num(row.get("winrate")) is not None:
            return {
                "scope": "hero",
                "winrate": _num(row.get("winrate")),
                "sample": _num(row.get("sample"), int),
                "lift": _num(row.get("lift")),
                "tier": str(row.get("tier") or ""),
            }
    rank = rank_by_id.get(aid)
    if rank and _num(rank.get("winrate")) is not None:
        return {
            "scope": "global",
            "winrate": _num(rank.get("winrate")),
            "sample": _num(rank.get("sample"), int),
            "lift": _num(rank.get("lift")),
            "tier": "",
        }
    return None


def build_hex_augment_panel(match: Match, store, cherry_items: list | None) -> dict:
    ver, warn = hex101.resolve_hex_version(store, match.patch)
    meta = store.get_meta(ver) if ver else {}
    aug_dict = (meta or {}).get("augments") or {}
    cherry_by_id = {}
    for item in cherry_items or []:
        if isinstance(item, dict) and type(item.get("id")) is int:
            cherry_by_id[item["id"]] = item

    all_aids = sorted({aid for p in match.participants for aid in p.augment_ids})
    hero_map = store.get_hero_augment_map(ver, all_aids) if ver else {}
    rank_by_id = {}
    if ver:
        for row in store.list_augment_rank(ver):
            rid = _num(row.get("id"), int)
            if rid is not None:
                rank_by_id[rid] = row

    name_cache: dict[int, tuple[str, bool]] = {}

    def name_of(aid: int) -> tuple[str, bool]:
        if aid not in name_cache:
            c_item = cherry_by_id.get(aid) or {}
            official = (_clean_cn_name(c_item.get("nameTRA"))
                        or _clean_cn_name((aug_dict.get(str(aid)) or {}).get("name_cn")))
            name_cache[aid] = (official or f"未命名强化（{aid}）", bool(official))
        return name_cache[aid]

    def build_augs(p) -> list[dict]:
        out = []
        for order, aid in enumerate(p.augment_ids, start=1):
            c_item = cherry_by_id.get(aid) or {}
            info = aug_dict.get(str(aid)) or {}
            lv = hex101._level_of(aid, aug_dict)
            if lv not in hex101.LEVEL_LABELS:
                lv = c_item.get("rarity") if c_item.get("rarity") in hex101.LEVEL_LABELS else "kGold"
            name, has_official = name_of(aid)
            out.append({
                "id": aid,
                "order": order,
                "name": name,
                "name_official": has_official,
                "rarity": lv,
                "rarity_label": hex101.LEVEL_LABELS.get(lv, "特殊") + "阶",
                "rarity_class": RARITY_CLASS.get(lv, "gold"),
                "tooltip": (info.get("tooltip") or "").strip(),
                "icon": _icon_url(c_item.get("augmentSmallIconPath")),
                "icon_large": _icon_url(c_item.get("augmentLargeIconPath")),
                "stats": _stats_for(aid, p.champion_id, hero_map, rank_by_id),
            })
        return out

    my_pid = match.player_id
    my_p = next((p for p in match.participants if p.is_player), None)
    if my_p is None and my_pid is not None:
        my_p = next((p for p in match.participants if p.participant_id == my_pid), None)
    own_team = my_p.team_id if my_p else None
    my_augments = build_augs(my_p) if my_p is not None else []

    team_ids = sorted({p.team_id for p in match.participants if p.team_id is not None},
                      key=lambda t: (0 if t == own_team else 1, t))
    teams = []
    for tid in team_ids:
        members = [p for p in match.participants if p.team_id == tid]
        members.sort(key=lambda p: (0 if p.is_player or p.participant_id == my_pid else 1, p.participant_id))
        players = []
        for p in members:
            players.append({
                "participant_id": p.participant_id,
                "champion_id": p.champion_id,
                "champion_label": hex101._champ_full(p.champion_id) if p.champion_id else "未知英雄",
                "is_player": bool(p.is_player or (my_pid is not None and p.participant_id == my_pid)),
                "augments": build_augs(p),
            })
        teams.append({"team_id": tid, "is_player_team": tid == own_team, "players": players})

    player_champ = my_p.champion_id if my_p and my_p.champion_id else match.player_champion_id
    return {
        "game_id": match.match_id,
        "version": ver,
        "version_warning": warn,
        "is_hex_mayhem": is_hex_mayhem_match(match),
        "player_champion_id": player_champ,
        "player_champion_label": hex101._champ_full(player_champ) if player_champ else "",
        "player_champion_short": hex101._champ_short(player_champ) if player_champ else "",
        "my_augments": my_augments,
        "teams": teams,
        "source_note": (
            "已选强化来自客户端赛后战绩（本局官方事实）；"
            "胜率/场次/lift 来自 101 数据站版本聚合统计，非本局实时胜率。"
        ),
    }


def player_augment_ids(match: Match | None) -> list[int]:
    if match is None:
        return []
    me = next((p for p in match.participants if p.is_player), None)
    if me is None and match.player_id is not None:
        me = next((p for p in match.participants if p.participant_id == match.player_id), None)
    return list(me.augment_ids) if me else []


def _picked_stat_line(stats: dict | None, champ_id: int | None) -> str:
    if not stats or stats.get("winrate") is None:
        return "101 暂无该强化统计。"
    who = (
        "全英雄胜率" if stats.get("scope") == "global"
        else f"{hex101._champ_short(champ_id) if champ_id else '本英雄'}持有胜率"
    )
    parts = [f"{who} {stats['winrate']}%"]
    if stats.get("sample") is not None:
        parts.append(f"{stats['sample']} 场")
    if stats.get("lift") is not None:
        lv = stats["lift"]
        parts.append(f"lift {lv:+g}")
    if stats.get("tier"):
        parts.append(f"{stats['tier']}级")
    return "【101版本聚合统计】统计口径：" + "，".join(parts) + "（非本局实时胜率）。"


def format_picked_augments_text(match: Match, store) -> str:
    """组装「本局已选强化」确定性来源块：名称/顺序是官方事实，胜率/lift 明确标为 101 版本聚合口径。"""
    if not is_hex_mayhem_match(match) or store is None:
        return ""
    my_ids = player_augment_ids(match)
    if not my_ids:
        return ""
    ver, _ = hex101.resolve_hex_version(store, match.patch)
    meta = store.get_meta(ver) if ver else {}
    aug_dict = (meta or {}).get("augments") or {}
    all_aids = sorted({aid for p in match.participants for aid in p.augment_ids})
    hero_map = store.get_hero_augment_map(ver, all_aids) if ver else {}
    rank_by_id = {}
    if ver:
        for row in store.list_augment_rank(ver):
            rid = _num(row.get("id"), int)
            if rid is not None:
                rank_by_id[rid] = row

    me = next((p for p in match.participants if p.is_player), None)
    if me is None and match.player_id is not None:
        me = next((p for p in match.participants if p.participant_id == match.player_id), None)
    champ_id = (me.champion_id if me and me.champion_id else match.player_champion_id)

    def label_of(aid: int) -> tuple[str, str]:
        info = aug_dict.get(str(aid)) or {}
        name = _clean_cn_name(info.get("name_cn")) or f"未命名强化{aid}号"
        lv = hex101._level_of(aid, aug_dict)
        rlabel = hex101.LEVEL_LABELS.get(lv, "特殊") + "阶"
        return name, rlabel

    lines = [
        f"【本局已选强化·官方事实】{hex101._champ_full(champ_id) if champ_id else '当前玩家'}本局按选取顺序实际已选 "
        f"{len(my_ids)} 个强化：" + "、".join(f"第{i}选 {label_of(aid)[0]}（{label_of(aid)[1]}）"
                                            for i, aid in enumerate(my_ids, start=1)) + "。"
    ]
    for i, aid in enumerate(my_ids, start=1):
        name, rlabel = label_of(aid)
        info = aug_dict.get(str(aid)) or {}
        tip = (info.get("tooltip") or "").strip() or "暂无描述"
        stats = _stats_for(aid, champ_id, hero_map, rank_by_id)
        lines.append(f"第{i}选 {name}（{rlabel}）：效果「{tip}」{_picked_stat_line(stats, champ_id)}")

    me_pid = me.participant_id if me else match.player_id
    others = []
    for p in match.participants:
        if not p.augment_ids or p.participant_id == me_pid:
            continue
        side = "我方" if (me and p.team_id == me.team_id) else "敌方"
        names = "、".join(label_of(aid)[0] for aid in p.augment_ids)
        others.append(f"{side} {hex101._champ_short(p.champion_id) if p.champion_id else p.participant_id}：{names}")
    if others:
        lines.append("【其余玩家本局已选强化·官方事实（仅列名称）】" + "；".join(others) + "。")
    lines.append(
        f"口径提醒：已选强化名称与选取顺序是本局官方事实（来源 客户端赛后战绩）；"
        f"胜率、场次数、lift、等级均为 101 数据站 {ver} 版本聚合统计，非本局胜率。"
    )
    return "\n".join(lines)
