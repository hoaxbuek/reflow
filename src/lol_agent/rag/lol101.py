"""101 数据站（国服）离线快照读取与确定性文本组装：只读本地 lol101/*.json，不修改 knowledge.json。"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from lol_agent.rag.stats_store import Lol101Store

DATA_DIR = Path(__file__).with_name("lol101")
SOURCE_NAME = "101数据站（国服）"
SOURCE_URL = "https://101.qq.com/#/rankings/rift"
LANE_LABELS = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "射手", "UTILITY": "辅助"}


@lru_cache(maxsize=4)
def load_snapshot(version_id: str, data_dir: str = "") -> dict:
    base = Path(data_dir) if data_dir else DATA_DIR
    path = base / f"{version_id}.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("heroes") else {}


def available_versions(data_dir: str = "") -> list[str]:
    base = Path(data_dir) if data_dir else DATA_DIR
    if not base.is_dir():
        return []
    vers = []
    for p in base.glob("*.json"):
        m = re.fullmatch(r"(\d+)\.(\d+)", p.stem)
        if m:
            vers.append(p.stem)
    return sorted(vers, key=lambda s: tuple(int(x) for x in s.split(".")), reverse=True)


def _version_tuple(v: str) -> tuple[int, int]:
    parts = v.split(".")
    return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0


def _pick_version(vers: list[str], game_version: str | None) -> tuple[str | None, str]:
    raw = (game_version or "").strip()
    m = re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)*", raw)
    if m:
        major, minor = int(m.group(1)), int(m.group(2))
        candidates = [f"{major}.{minor}"]
        if major == 26:
            candidates.append(f"16.{minor}")
        target = next((c for c in candidates if c in vers), None)
        if target:
            return target, ""
        label = f"{major}.{minor}"
        best = min(vers, key=lambda v: (abs(_version_tuple(v)[0] - major),
                                        abs(_version_tuple(v)[1] - minor), -_version_tuple(v)[0]))
        warn = f"本局版本线 {label} 无对应 101 快照，以下使用 {best} 快照数据（非本局精确补丁）"
        return best, warn
    best = vers[0]
    return best, ""


def resolve_snapshot(game_version: str | None = None, data_dir: str = ""):
    """解析 101 快照来源：生产默认返回 SQLite 视图（不整文件加载）；指定 data_dir 时兼容测试 JSON 目录。"""
    if not data_dir:
        store = Lol101Store()
        try:
            vers = store.available_versions()
        except Exception:
            vers = []
        if vers:
            ver, warn = _pick_version(vers, game_version)
            return store.view(ver), ver, warn
    vers = available_versions(data_dir)
    if not vers:
        return {}, "", ""
    ver, warn = _pick_version(vers, game_version)
    return load_snapshot(ver, data_dir), ver, warn


def _lane_stats_map(snap, player_id: int) -> dict:
    if hasattr(snap, "store"):
        return snap.store.get_lane_stats(snap.version, player_id)
    return (snap.get("heroes", {}).get(str(player_id), {}).get("lane_stats") or {})


def _lane_detail_map(snap, player_id: int, lane: str) -> dict:
    if hasattr(snap, "store"):
        return snap.store.get_lane_detail(snap.version, player_id, lane)
    return (snap.get("heroes", {}).get(str(player_id), {}).get("lanes", {}).get(lane) or {})


def _lane_matchups_list(snap, player_id: int, lane: str) -> list[dict]:
    if hasattr(snap, "store"):
        return snap.store.list_lane_cards(snap.version, player_id, lane)
    return _lane_detail_map(snap, player_id, lane).get("matchups") or []


def _hero_name(snap: dict, cid: int) -> str:
    return (snap.get("dictionaries", {}).get("heroes") or {}).get(str(cid), str(cid))


def _item_name(snap: dict, iid: int) -> str:
    return (snap.get("dictionaries", {}).get("items") or {}).get(str(iid), f"装备{iid}")


def _perk_name(snap: dict, pid: int) -> str:
    return (snap.get("dictionaries", {}).get("perks") or {}).get(str(pid), str(pid))


def _spell_name(snap: dict, sid: int) -> str:
    return (snap.get("dictionaries", {}).get("spells") or {}).get(str(sid), str(sid))


def find_matchup_card(snap: dict, player_id: int | None, opponent_id: int | None,
                      lane: str | None) -> tuple[dict | None, dict]:
    if not snap or not player_id or not opponent_id or lane not in LANE_LABELS:
        return None, {}
    if hasattr(snap, "store"):
        card = snap.store.get_card(snap.version, player_id, lane, opponent_id)
        return card, _lane_detail_map(snap, player_id, lane)
    lane_node = _lane_detail_map(snap, player_id, lane)
    for card in lane_node.get("matchups") or []:
        if card.get("opponent_id") == opponent_id:
            return card, lane_node
    return None, lane_node


def _fit_parts(header: str, parts: list[str], footer: str, max_chars: int) -> str:
    """在 max_chars 内按顺序整段装入非空段落（绝不截断半句）；首段 header 必保留。"""
    out = header
    for p in parts:
        if not p:
            continue
        if len(out) + 1 + len(p) + len(footer) <= max_chars:
            out += "\n" + p
    return out + footer


def format_matchup_card(card: dict, *, player_id: int, lane: str, snap: dict, warn: str = "",
                        hypothetical: bool = False, max_chars: int = 490) -> dict:
    opp_id = card["opponent_id"]
    p_name, o_name = _hero_name(snap, player_id), _hero_name(snap, opp_id)
    lane_label = LANE_LABELS[lane]
    side_label = "劣势对位榜" if card.get("side") == "bad" else "优势对位榜"
    tag = "【假设对位参考·101国服攻略·非本局对位】" if hypothetical else "【101国服对位攻略·版本聚合非本局实录】"
    summary = (card.get("summary") or "").strip().rstrip("。")
    header = (f"{tag}{lane_label}：{p_name} 对 {o_name}，胜率 {card['win_rate']}%"
              f"（{card['total_games']} 场，101{side_label}第 {card.get('rank', 1)} 名）"
              + (f"——{summary}。" if summary else "。"))
    footer_warn = f"；注意：{warn}" if warn else ""
    footer = (f"\n来源：{SOURCE_NAME} {snap.get('version_id')} 版本（{snap.get('tier_label', '全段位')}聚合），"
              f"非本局实录{footer_warn}。")

    laning_lines = [
        f"{it['stage']}级：{it['text'].rstrip('。')}"
        for it in (card.get("laning") or []) if it.get("text")
    ]
    laning_text = "分阶段对线：" + "；".join(laning_lines) if laning_lines else ""
    tips = card.get("skill_tips") or {}
    tips_text = ("技能应对：" + "；".join(
        f"{k} {tips[k].rstrip('。')}" for k in ("Q", "W", "R") if tips.get(k))) if tips else ""
    items_text = "对位出装：" + "；".join(s.rstrip("。") for s in card.get("items")[:2]) if card.get("items") else ""
    rune_spell = []
    if card.get("runes"):
        rune_spell.append("符文：" + card["runes"][0].rstrip("。"))
    if card.get("spells"):
        rune_spell.append("技能：" + card["spells"].rstrip("。"))
    rs_text = "；".join(rune_spell)
    tf_text = f"团战：{card['teamfight']}" if card.get("teamfight") else ""

    # 优先级：分阶段对线 > 技能应对 > 团战 > 出装/符文（出装符文另有专门查询入口）。
    text = _fit_parts(header, [laning_text, tips_text, tf_text, items_text, rs_text], footer, max_chars)
    ver = snap.get("version_id", "")
    return {
        "id": f"lol101/{ver}/{lane}/{player_id}-{opp_id}",
        "title": f"101国服对位攻略：{p_name} vs {o_name}",
        "source": SOURCE_URL,
        "patch": ver,
        "champions": [player_id, opp_id],
        "text": text,
    }


def find_cards_for_pair(snap: dict, player_id: int | None, opponent_id: int | None,
                        lane: str | None = None, max_lanes: int = 2) -> list[tuple[dict, str]]:
    """查某对位组合在快照中有 101 卡的 (card, lane) 列表。

    有指定 lane 只查该 lane，否则按标准分路顺序最多取 max_lanes 个。
    """
    if not snap or not player_id or not opponent_id:
        return []
    lanes = [lane] if lane in LANE_LABELS else ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    out = []
    for l in lanes:
        card, _ = find_matchup_card(snap, player_id, opponent_id, l)
        if card:
            out.append((card, l))
            if len(out) >= max_lanes:
                break
    return out


def lane_stat_note(snap: dict, player_id: int, lane: str) -> str:
    ls = _lane_stats_map(snap, player_id).get(lane)
    if not ls:
        return ""
    return f"{LANE_LABELS[lane]}登场胜率 {ls.get('win_rate')}%（该英雄走此分路占比 {ls.get('lane_ratio')}%）"


def format_strength_entry(snap: dict, lane: str, *, top_n: int = 10, warn: str = "") -> dict | None:
    rows = (snap.get("rankings") or {}).get(lane) or []
    if not rows:
        return None
    lane_label = LANE_LABELS[lane]
    lines = []
    for r in rows[:top_n]:
        lines.append(f"{r['rank']}. {_hero_name(snap, r['hero_id'])}：胜率 {r['win_rate']}%、登场 {r['pick_rate']}%、"
                     f"禁用 {r['ban_rate']}%（{r['tier']}）")
    warn_part = f"；注意：{warn}" if warn else ""
    text = (f"【101国服分路强度榜·非本局事实】{lane_label}（全段位综合）强度前 {len(lines)} 名：\n"
            + "\n".join(lines)
            + f"\n来源：{SOURCE_NAME} {snap.get('version_id')} 版本聚合，非本局对局事实{warn_part}。")
    return {"id": f"lol101/{snap.get('version_id')}/{lane}/strength",
            "title": f"101国服{lane_label}强度榜（{snap.get('version_id')}）",
            "source": SOURCE_URL, "patch": str(snap.get("version_id", "")), "text": text}


def _fmt_build_group(snap: dict, label: str, rows: list[dict]) -> str:
    parts = []
    for r in rows[:2]:
        names = "+".join(_item_name(snap, i) for i in r["equip_ids"])
        parts.append(f"{names}（登场 {r['pick_rate']}%、胜率 {r['win_rate']}%）")
    return f"{label}：" + "；".join(parts) if parts else ""


def format_lane_guide(snap: dict, player_id: int, lane: str, *, kinds: tuple[str, ...] | list[str],
                      lane_reason: str = "", warn: str = "") -> dict | None:
    node = _lane_detail_map(snap, player_id, lane)
    if not node:
        return None
    lane_label = LANE_LABELS[lane]
    parts = []
    stat_note = lane_stat_note(snap, player_id, lane)
    header = (f"【101国服英雄打法参考·非本局事实】{_hero_name(snap, player_id)}（{lane_label}分路）"
              + (f"（{lane_reason}）" if lane_reason else "") + f"：{stat_note or '版本聚合数据'}" )

    if "build" in kinds and node.get("build"):
        b = node["build"]
        bparts = [_fmt_build_group(snap, "出门", b.get("starting") or []),
                  _fmt_build_group(snap, "鞋子", b.get("shoes") or []),
                  _fmt_build_group(snap, "核心", b.get("core") or []),
                  _fmt_build_group(snap, "第4件", b.get("forth") or [])]
        parts.append("出装推荐：" + "｜".join(x for x in bparts if x))
    if "runes" in kinds and node.get("runes"):
        rparts = []
        for r in node["runes"][:2]:
            ids = r["primary_ids"] + r["sub_ids"]
            rnames = "、".join(_perk_name(snap, i) for i in ids)
            stats = "、".join(_perk_name(snap, i) for i in r["stat_ids"])
            rparts.append(f"{rnames}（碎片：{stats}）登场 {r['pick_rate']}%、胜率 {r['win_rate']}%、{r['games']} 场")
        parts.append("符文推荐：" + "；".join(rparts))
    if "skills" in kinds and node.get("skills"):
        sparts = []
        for s in node["skills"][:2]:
            sname = "+".join(_spell_name(snap, i) for i in s["spell_ids"])
            sparts.append(f"{sname}（胜率 {s['win_rate']}%、登场 {s['pick_rate']}%）")
        parts.append("召唤师技能：" + "；".join(sparts))
    if "skill_points" in kinds and node.get("skill_points"):
        spp = []
        for group in node["skill_points"][:1]:
            for v in group.get("variants")[:2]:
                order_str = "→".join(v["level_order"][:15])
                spp.append(f"{order_str}（{v['pick_rate']}% 人使用，胜率 {v['win_rate']}%）")
        if spp:
            parts.append("技能加点（前15级）：" + "；".join(spp))
    if "jungle" in kinds and node.get("jungle"):
        jparts = []
        for j in node["jungle"][:3]:
            side_label = "蓝开" if j.get("side") == "blue" else ("红开" if j.get("side") == "red" else "")
            camps = "→".join((snap.get("dictionaries", {}).get("camps") or {}).get(c, c) for c in j["camps"])
            jparts.append(f"{side_label}{camps}（{j['games']} 场，登场 {j['pick_rate']}%、胜率 {j['win_rate']}%）")
        parts.append("刷野路线：" + "；".join(jparts))
    if "duration" in kinds and node.get("duration"):
        dparts = [f"{d['range']}胜率 {d['win_rate']}%" for d in node["duration"]]
        parts.append("时长曲线：" + "、".join(dparts))

    if not parts:
        return None
    footer_warn = f"；注意：{warn}" if warn else ""
    footer = f"\n来源：{SOURCE_NAME} {snap.get('version_id')} 版本聚合，非本局事实{footer_warn}。"
    text = _fit_parts(header + "。", parts, footer, max_chars=560)
    return {
        "id": f"lol101/{snap.get('version_id')}/{lane}/guide/{player_id}",
        "title": f"101国服出装符文与路线参考：{_hero_name(snap, player_id)}",
        "source": SOURCE_URL,
        "patch": str(snap.get("version_id", "")),
        "text": text,
    }


def format_recommendation_fallback(snap: dict, player_id: int, lane: str, *,
                                   good: bool = True, limit: int = 5, warn: str = "") -> dict | None:
    """OP.GG 无推荐时的 101 补充榜：按 101 卡里的胜率排序，单独标为 101 来源，不与 OP.GG 混排。"""
    cards = list(_lane_matchups_list(snap, player_id, lane))
    if not cards:
        return None
    if good:
        cards.sort(key=lambda c: -float(c.get("win_rate") or 0.0))
        title_word = "优势对位"
    else:
        cards.sort(key=lambda c: float(c.get("win_rate") or 0.0))
        title_word = "劣势对位"
    picked = cards[:limit]
    lines = [f"{i+1}. {_hero_name(snap, c['opponent_id'])}："
             f"{_hero_name(snap, player_id)} 胜率 {c['win_rate']}%（{c['total_games']} 场）"
             for i, c in enumerate(picked)]
    warn_part = f"；注意：{warn}" if warn else ""
    text = (f"【101国服{title_word}推荐·补充来源·非本局事实】OP.GG 当前无该分路全量胜率推荐，以下用 101 国服补充"
            f"（{LANE_LABELS[lane]}分路，按 101 卡胜率排序）：\n" + "\n".join(lines)
            + f"\n来源：{SOURCE_NAME} {snap.get('version_id')} 版本聚合，非本局对局事实{warn_part}。")
    return {"id": f"lol101/{snap.get('version_id')}/{lane}/rec/{player_id}-{'g' if good else 'b'}",
            "title": f"101国服{title_word}补充榜：{_hero_name(snap, player_id)}",
            "source": SOURCE_URL, "patch": str(snap.get("version_id", "")), "text": text}


def best_lane_by_ratio(snap: dict, player_id: int) -> str | None:
    stats = _lane_stats_map(snap, player_id)
    if not stats:
        return None
    return max(stats.items(), key=lambda kv: kv[1].get("lane_ratio", 0.0))[0]
