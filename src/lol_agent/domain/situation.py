"""第 M 分钟宏观局势账本：纯 Python 确定性计算，把官方事实、规则推算、位置代理和画面观察分层输出。

铁律：
- 双方打野只按官方 position（来自 SGP teamPosition）识别，不用旧 timeline.lane 或补刀类型猜测。
- 资源归属只按 killer_id 反查名册队伍（LCU ELITE_MONSTER_KILL 的 teamId 字段实测为 0，不可信）。
- 第 M 分钟严格按事件 timestamp_ms <= 目标时刻过滤，不依赖帧自带事件归属。
- 召唤师技能只给配置与静态基础冷却参考，绝不编造剩余冷却；画面观察只取与目标时段重叠的部分。
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

from lol_agent.domain.playstyle import (POS_CN, archetype_label, archetype_meta, archetype_note_id, classify_archetype,
                                        classify_stage, extract_stage_part, hero_assignment, pos_stage_note_id)
from lol_agent.domain.review import Match
from lol_agent.domain.swings import clock

ROLE_LABELS = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "射手", "UTILITY": "辅助"}
ROLE_ORDER = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
LANE_FROM_EVENT = {"TOP_LANE": "TOP", "MID_LANE": "MIDDLE", "BOT_LANE": "BOTTOM",
                   "TOP": "TOP", "MIDDLE": "MIDDLE", "MID": "MIDDLE", "BOTTOM": "BOTTOM"}
TOWER_LABELS = {"OUTER_TURRET": "外塔", "INNER_TURRET": "二塔", "BASE_TURRET": "高地塔", "NEXUS_TURRET": "门牙塔"}
TOWER_INIT_SR = {"OUTER_TURRET": 3, "INNER_TURRET": 3, "BASE_TURRET": 3, "NEXUS_TURRET": 2}
DRAGON_SUB_LABELS = {
    "EARTH_DRAGON": "土龙", "WATER_DRAGON": "水龙", "OCEAN_DRAGON": "水龙", "AIR_DRAGON": "风龙",
    "FIRE_DRAGON": "火龙", "HEXTECH_DRAGON": "海克斯龙", "CHEMTECH_DRAGON": "炼金龙", "ELDER_DRAGON": "远古龙",
}
MONSTER_GROUPS = ("DRAGON", "HORDE", "RIFTHERALD", "BARON_NASHOR", "ATAKHAN")

# 以下地图锚点坐标均在 mapId=11 的真实时间线事件/出生帧中核对；中心对称点约 (7416, 7465)。
_S_CENTER = 14881  # 中心点 x + y
_BLUE_FOUNTAIN = (400, 400)
_RED_FOUNTAIN = (14500, 14500)
_DRAGON_PIT = (9850, 4450)
_HERALD_PIT = (4650, 9900)
_TOP_AXIS_D = -9500.0  # 上路走廊中心线 d = x - y 约为 -9500

_OUTER_TOWERS = {
    (100, "TOP", "OUTER_TURRET"): (981, 10441),
    (100, "MIDDLE", "OUTER_TURRET"): (5846, 6396),
    (100, "BOTTOM", "OUTER_TURRET"): (10504, 1029),
    (200, "TOP", "OUTER_TURRET"): (4318, 13875),
    (200, "MIDDLE", "OUTER_TURRET"): (8955, 8510),
    (200, "BOTTOM", "OUTER_TURRET"): (13861, 4516),
}
_INNER_TOWERS = {
    (100, "TOP", "INNER_TURRET"): (1512, 6699),
    (100, "MIDDLE", "INNER_TURRET"): (5048, 4812),
    (100, "BOTTOM", "INNER_TURRET"): (6919, 1483),
    (200, "TOP", "INNER_TURRET"): (7943, 13411),
    (200, "MIDDLE", "INNER_TURRET"): (9784, 10118),  # 由蓝方中路二塔绕中心 (7416, 7465) 中心对称求得
    (200, "BOTTOM", "INNER_TURRET"): (13320, 8231),  # 由蓝方上路二塔绕中心 (7416, 7465) 中心对称求得
}

# 常规刷新参考间隔（仅作 【规则推算】 标注的参考，不冒充实时野怪存活/计时器读取）。
DRAGON_RESPAWN_REF_MS = 300_000
BARON_FIRST_SPAWN_REF_MIN = 20

_COSMIC_INSIGHT_ID = 8347
_TEAM_NAMES = {100: "蓝方", 200: "红方"}
_CLOCK_RE = re.compile(r"(?<!\d)(\d{1,3}):([0-5]\d)(?!\d)")


@lru_cache(maxsize=2)
def load_spell_meta() -> dict:
    path = Path(__file__).resolve().parents[1] / "rag" / "summoner_spells.json"
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {"spells": {}, "runes": {}}


@lru_cache(maxsize=2)
def _champion_labels() -> dict[str, str]:
    path = Path(__file__).resolve().parents[1] / "rag" / "champion_names.json"
    try:
        data = json.loads(path.read_text("utf-8")).get("champions", {})
    except (OSError, ValueError):
        return {}
    out = {}
    for cid, meta in data.items():
        title, hero_name = meta.get("name", ""), meta.get("hero_name", "")
        out[str(cid)] = f"{title} {hero_name}" if title and hero_name else (title or hero_name or str(cid))
    return out


def _champ_label(champion_id: int | None) -> str:
    return _champion_labels().get(str(champion_id), f"英雄{champion_id}" if champion_id else "未知英雄")


def _dist(a: tuple[float, float], b: tuple[float, float]) -> int:
    return round(math.hypot(a[0] - b[0], a[1] - b[1]))


def _team_side(team_id: int | None) -> str:
    return _TEAM_NAMES.get(team_id, f"{team_id}队")


def describe_position(pos: dict | None, *, is_rift: bool = True, alive_towers: set | None = None) -> str:
    """把地图坐标翻译成中文区域名；非峡谷地图不按三路命名。"""
    if not pos or type(pos.get("x")) is not int or type(pos.get("y")) is not int:
        return "坐标未知"
    x, y = pos["x"], pos["y"]
    if not is_rift:
        return f"地图坐标 ({x},{y}) 区域（非峡谷地图，不按三路命名）"
    xy = (x, y)
    if _dist(xy, _BLUE_FOUNTAIN) <= 2300:
        return "蓝方泉水/基地圈内"
    if _dist(xy, _RED_FOUNTAIN) <= 2300:
        return "红方泉水/基地圈内"
    if _dist(xy, _DRAGON_PIT) <= 1500:
        return "小龙坑及周边"
    if _dist(xy, _HERALD_PIT) <= 1650:
        return "先锋/巢虫/大龙坑周边"

    # 塔 proximity：区分塔是否已被拆，避免把已拆位置说成仍有塔掩护
    candidates = []
    for table, label_word in ((_OUTER_TOWERS, "外塔"), (_INNER_TOWERS, "二塔")):
        for (team, lane, ttype), tpos in table.items():
            d = _dist(xy, tpos)
            if d <= 1350:
                alive = (alive_towers is None or (team, lane, ttype) in alive_towers)
                suffix = "" if alive else "（已拆原址）"
                lane_word = {"TOP": "上路", "MIDDLE": "中路", "BOTTOM": "下路"}[lane]
                candidates.append((d, f"{_team_side(team)}{lane_word}{label_word}{suffix}附近"))
    if candidates:
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    s = x + y
    d = x - y
    if d <= -6000 and 2500 <= s <= 25000:
        if s < 10800:
            return "上路蓝方外塔内侧走廊"
        if s <= 12400:
            return "上路蓝方外塔侧走廊"
        if s < 17200:
            return "上路两外塔之间对线走廊"
        if s <= 18800:
            return "上路红方外塔侧走廊"
        return "上路红方外塔内侧走廊"
    if d >= 6000 and 2500 <= s <= 25000:
        if s < 10800:
            return "下路蓝方外塔内侧走廊"
        if s <= 12400:
            return "下路蓝方外塔侧走廊"
        if s < 17200:
            return "下路两外塔之间对线走廊"
        if s <= 18800:
            return "下路红方外塔侧走廊"
        return "下路红方外塔内侧走廊"
    if abs(d) <= 2800 and 9000 <= s <= 21000:
        if s < 11400:
            return "中路蓝方外塔内侧走廊"
        if s < 13200:
            return "中路蓝方外塔侧"
        if s <= 16500:
            return "中路河道交汇段"
        if s <= 18200:
            return "中路红方外塔侧"
        return "中路红方外塔内侧走廊"
    if 11200 <= s <= 18500 and 2800 < abs(d) < 6000:
        return "上河道（先锋/大龙侧）" if d < 0 else "下河道（小龙侧）"
    if s < 12500:
        side = "上半野区（上路侧）" if d < -1500 else ("下半野区（下路侧）" if d > 1500 else "中路两侧蓝方野区")
        return f"蓝方{side}" + ("（近蓝方基地）" if s < 5000 else "")
    if s > 17200:
        side = "上半野区（上路侧）" if d < -1500 else ("下半野区（下路侧）" if d > 1500 else "中路两侧红方野区")
        return f"红方{side}" + ("（近红方基地）" if s > 24500 else "")
    return f"河道/野区过渡带（坐标 {x},{y}）"


def _tower_destroyed_list(match: Match, target_ms: int) -> list[dict]:
    team_by_pid = {p.participant_id: p.team_id for p in match.participants if p.team_id}
    destroyed = []
    for e in match.key_events:
        if e.kind != "BUILDING_KILL" or e.timestamp_ms > target_ms:
            continue
        tower_type = e.tower_type or (e.target if e.target in TOWER_LABELS else None)
        is_tower = (e.building_type == "TOWER_BUILDING") or (e.building_type is None and tower_type is not None)
        if not is_tower or not tower_type:
            continue
        killer_team = team_by_pid.get(e.killer_id)
        owner = e.team_id if e.team_id in (100, 200) else (
            200 if killer_team == 100 else (100 if killer_team == 200 else None))
        if owner not in (100, 200):
            continue
        lane = LANE_FROM_EVENT.get(e.lane_type or "", None)
        destroyed.append({"owner": owner, "lane": lane, "tower_type": tower_type,
                          "timestamp_ms": e.timestamp_ms, "killer_team": killer_team})
    return destroyed


def _objective_ledger(match: Match, target_ms: int, minute: int, is_rift: bool) -> tuple[str, set]:
    """返回 (资源与塔文本, 仍存活的外/二塔集合)。严格只用 <= target_ms 的事件。"""
    team_by_pid = {p.participant_id: p.team_id for p in match.participants if p.team_id}
    kills_by_group: dict[str, list] = {g: [] for g in MONSTER_GROUPS}
    unknown_owner = 0
    for e in match.key_events:
        if e.kind != "ELITE_MONSTER_KILL" or e.timestamp_ms > target_ms:
            continue
        mt = e.monster_type
        sub = e.monster_subtype
        if not mt:
            # 兼容旧快照只写 target 的情况（target 可能是 EARTH_DRAGON 或 HORDE）
            tgt = e.target or ""
            if tgt in MONSTER_GROUPS:
                mt = tgt
            elif tgt.endswith("DRAGON"):
                mt, sub = "DRAGON", sub or tgt
            else:
                mt = tgt or None
        if mt not in kills_by_group:
            continue
        owner = team_by_pid.get(e.killer_id)
        if owner not in (100, 200) and e.team_id in (100, 200):
            owner = e.team_id
        if owner not in (100, 200):
            unknown_owner += 1
            continue
        kills_by_group[mt].append((e.timestamp_ms, owner, sub))

    lines = [f"【第 {minute} 分钟资源与防御塔账本 · 官方事件精确统计，截至 {clock(target_ms)}（不含之后事件）】"]

    if not is_rift:
        kill_blue = kill_red = 0
        for e in match.key_events:
            if e.kind != "CHAMPION_KILL" or e.timestamp_ms > target_ms:
                continue
            team = team_by_pid.get(e.killer_id)
            if team == 100:
                kill_blue += 1
            elif team == 200:
                kill_red += 1
        lines.append(
            f"【官方事实】 非峡谷地图比分（map_id={match.map_id}）："
            f"截至该时刻蓝方击杀 {kill_blue} 次、红方击杀 {kill_red} 次。"
        )
        lines.append(
            "【口径说明】 非峡谷地图不按召唤师峡谷的小龙首刷、巢虫、先锋或大龙刷新规则统计与推算；"
            "下方仅统计本图真实摧毁的建筑事件。"
        )
        destroyed_non = _tower_destroyed_list(match, target_ms)
        towers_b = sum(1 for d in destroyed_non if d["owner"] == 100)
        towers_r = sum(1 for d in destroyed_non if d["owner"] == 200)
        inhib_b = sum(1 for e in match.key_events
                      if e.kind == "BUILDING_KILL" and e.building_type == "INHIBITOR_BUILDING"
                      and e.timestamp_ms <= target_ms and team_by_pid.get(e.killer_id) == 200)
        inhib_r = sum(1 for e in match.key_events
                      if e.kind == "BUILDING_KILL" and e.building_type == "INHIBITOR_BUILDING"
                      and e.timestamp_ms <= target_ms and team_by_pid.get(e.killer_id) == 100)
        lines.append(f"【官方事实】 被摧毁防御塔：蓝方损失 {towers_b} 座、红方损失 {towers_r} 座；"
                     f"被摧毁水晶兵营事件：蓝方损失 {inhib_b} 次、红方损失 {inhib_r} 次（事件计数）。")
        return "\n".join(lines), set()

    dragons = kills_by_group["DRAGON"]
    team_dragon_parts = []
    for team in (100, 200):
        own = sorted((t, sub) for t, ow, sub in dragons if ow == team)
        detail = "、".join(f"{DRAGON_SUB_LABELS.get(sub, sub or '龙')} {clock(t)}" for t, sub in own)
        team_dragon_parts.append(f"{_team_side(team)} {len(own)} 条" + (f"（{detail}）" if own else ""))
    lines.append("【官方事实】 小龙击杀：" + "；".join(team_dragon_parts) + "。")

    if dragons:
        last_ts = max(t for t, _, _ in dragons)
        elapsed_s = max(0, (target_ms - last_ts) // 1000)
        em, es = divmod(elapsed_s, 60)
        elapsed_str = f"{em} 分钟 {es} 秒" if em else f"{es} 秒"
        ref_clock = clock(last_ts + DRAGON_RESPAWN_REF_MS)
        lines.append(f"【规则推算】 距上次小龙被击杀（{clock(last_ts)}）已过去 {elapsed_str}；按击杀后 "
                     f"{DRAGON_RESPAWN_REF_MS // 1000} 秒常规重生间隔推算，刷新窗口参考在 {ref_clock} 左右"
                     "（推算非实时计时器，具体以本版本规则为准）。")
    else:
        ref_clock = clock(DRAGON_RESPAWN_REF_MS)
        lines.append(f"【规则推算】 截至该时刻尚无小龙击杀记录；按常规首刷 {DRAGON_RESPAWN_REF_MS // 1000} 秒参考推算，"
                     f"首刷窗口约在 {ref_clock} 左右（规则推算）。")

    horde = kills_by_group["HORDE"]
    horde_blue = sum(1 for _, ow, _ in horde if ow == 100)
    horde_red = sum(1 for _, ow, _ in horde if ow == 200)
    horde_times = "、".join(f"{clock(t)}（{_team_side(ow)}）" for t, ow, _ in sorted(horde))
    lines.append(f"【官方事实】 虚空巢虫已记录击杀 {len(horde)} 只（蓝方 {horde_blue} 只、红方 {horde_red} 只）"
                 + (f"，时间：{horde_times}" if horde else "") + "。")

    for group, label in (("RIFTHERALD", "峡谷先锋"), ("BARON_NASHOR", "纳什男爵（大龙）"), ("ATAKHAN", "厄塔汗")):
        rows = sorted(kills_by_group[group])
        if not rows and group == "ATAKHAN":
            continue
        b = sum(1 for _, ow, _ in rows if ow == 100)
        r = sum(1 for _, ow, _ in rows if ow == 200)
        extra = ""
        if group == "BARON_NASHOR" and not rows:
            extra = f"；大龙常规在开局 {BARON_FIRST_SPAWN_REF_MIN} 分钟后进入刷新窗口（规则参考，非本局计时器）"
        times = "、".join(f"{clock(t)} {_team_side(ow)}" for t, ow, _ in rows)
        lines.append(f"【官方事实】 {label}已记录击杀 {len(rows)} 只（蓝方 {b} 只、红方 {r} 只）"
                     + (f"：{times}" if times else "") + extra + "。")
    if unknown_owner:
        lines.append(
            f"【官方事实】 另有 {unknown_owner} 次大型野怪击杀因击杀者身份缺失未能确认归属队伍，"
            "未计入上方两队统计。"
        )

    alive_towers: set = set()
    if is_rift:
        destroyed = _tower_destroyed_list(match, target_ms)
        destroyed_keys = {}
        for item in destroyed:
            key = (item["owner"], item["lane"], item["tower_type"])
            destroyed_keys.setdefault(key, []).append(item["timestamp_ms"])
        turret_lines = []
        for (team, lane, ttype), _ in _OUTER_TOWERS.items():
            times = destroyed_keys.get((team, lane, ttype), [])
            lane_word = {"TOP": "上路", "MIDDLE": "中路", "BOTTOM": "下路"}[lane]
            if times:
                turret_lines.append(f"{_team_side(team)}{lane_word}外塔已于 {clock(min(times))} 被摧毁")
            else:
                turret_lines.append(f"{_team_side(team)}{lane_word}外塔仍在")
                alive_towers.add((team, lane, ttype))
        for (team, lane, ttype) in _INNER_TOWERS:
            times = destroyed_keys.get((team, lane, ttype), [])
            if not times:
                alive_towers.add((team, lane, ttype))
        blue_towers_lost = sum(1 for d in destroyed if d["owner"] == 100)
        red_towers_lost = sum(1 for d in destroyed if d["owner"] == 200)
        lines.append(f"【官方事实】 外塔逐座状态：{'；'.join(turret_lines)}。")
        lines.append(
            f"【官方事实】 截至该时刻累计被摧毁防御塔（不含水晶兵营）："
            f"蓝方损失 {blue_towers_lost} 座、红方损失 {red_towers_lost} 座。"
        )
    else:
        destroyed = _tower_destroyed_list(match, target_ms)
        lines.append(
            f"【官方事实】 非峡谷地图（map_id={match.map_id}）："
            f"截至该时刻记录防御塔摧毁 {len(destroyed)} 座，不按三路统计。"
        )
    return "\n".join(lines), alive_towers


def _spell_names(spell_ids: list[int | None]) -> str:
    meta = load_spell_meta().get("spells", {})
    names = []
    for sid in spell_ids:
        if type(sid) is not int:
            continue
        names.append((meta.get(str(sid)) or {}).get("name") or f"技能{sid}")
    return "+".join(names) if names else "未记录"


def _spells_lines(match: Match) -> list[str]:
    meta = load_spell_meta()
    spell_table = meta.get("spells", {})
    perk_table = meta.get("runes", {})
    cosmic = perk_table.get(str(_COSMIC_INSIGHT_ID), {"name": "星界洞悉", "summoner_haste": 18})
    lines = []
    used_spell_ids: set[int] = set()
    cosmic_owners = []
    for team in (100, 200):
        members = [p for p in match.participants if p.team_id == team]
        members.sort(key=lambda p: (ROLE_ORDER.index(p.position) if p.position in ROLE_ORDER else 99, p.participant_id))
        parts = []
        for p in members:
            ids = [p.spell1_id, p.spell2_id]
            used_spell_ids.update(i for i in ids if type(i) is int)
            has_cosmic = _COSMIC_INSIGHT_ID in (p.perk_ids or [])
            if has_cosmic:
                cosmic_owners.append(p)
            name = _champ_label(p.champion_id)
            role_word = ROLE_LABELS.get(p.position or "", "分路未确认")
            tag = "（你）" if p.is_player else ""
            cosmic_mark = "（星界洞悉）" if has_cosmic else ""
            parts.append(f"{tag}{name}·{role_word}（{p.participant_id}号）：{_spell_names(ids)}{cosmic_mark}")
        if parts:
            lines.append(f"{_team_side(team)}技能配置：" + "；".join(parts) + "。")
    missing_spells = sum(1 for p in match.participants if p.spell1_id is None and p.spell2_id is None)
    if missing_spells and missing_spells == len(match.participants):
        lines.append("【官方事实】 当前名册未记录召唤师技能 ID（旧缓存可能未存），连接客户端重新加载本局可补齐。")

    cd_parts = []
    for sid in sorted(used_spell_ids):
        entry = spell_table.get(str(sid)) or {}
        cd = entry.get("cooldown")
        if type(cd) is int:
            cd_parts.append(f"{entry.get('name') or sid}基础冷却 {cd} 秒")
    if cd_parts:
        lines.append("（机制参考·非剩余冷却） 客户端静态基础冷却：" + "、".join(cd_parts) + "。")
    if cosmic_owners:
        who = "、".join(f"{p.participant_id}号（{_champ_label(p.champion_id)}）" for p in cosmic_owners)
        lines.append(f"（机制参考） 带{cosmic['name']}（+{cosmic['summoner_haste']} 召唤师技能急速）者：{who}。"
                     "技能急速会缩短冷却，但赛后时间线不记录施放时刻，因此无法确认任何人此刻剩余冷却。")
    else:
        lines.append(
            "（机制参考） 赛后时间线不记录召唤师技能施放时刻，上述仅为静态基础冷却，"
            "无法据此断定当前技能已转好或未转好。"
        )
    return lines


def _visual_lines(replay_clip: dict | None, target_ms: int, minute: int) -> tuple[str | None, str | None]:
    if not replay_clip:
        return None, (
            "无已挂载的回放画面片段；若需核验技能冷却栏、真实兵线或小地图眼位，"
            "可在回放页导入对应时刻截图后追问。"
        )
    start_ms = replay_clip.get("start_ms")
    end_ms = replay_clip.get("end_ms")
    obs_list = replay_clip.get("observations") or []
    window_start = max(0, target_ms - 60_000)
    window_end = target_ms + 60_000
    relevant = []
    for obs in obs_list:
        times = [t for t in (obs.get("times") or []) if type(t) is int]
        overlap_times = [t for t in times if window_start <= t <= window_end]
        if overlap_times:
            relevant.append((min(overlap_times), max(overlap_times), str(obs.get("text") or "")))
        elif times and start_ms is not None and end_ms is not None and window_start <= start_ms <= window_end:
            relevant.append((min(times), max(times), str(obs.get("text") or "")))
    frame_obs = []
    for item in replay_clip.get("frame_observations") or []:
        game_ms = item.get("game_ms") if isinstance(item, dict) else None
        texts = item.get("observations") if isinstance(item, dict) else None
        if type(game_ms) is int and window_start <= game_ms <= window_end and texts:
            clean = [str(t)[:160] for t in texts[:6] if t]
            if clean:
                frame_obs.append((abs(game_ms - target_ms), game_ms, "；".join(clean)))
    frame_obs.sort(key=lambda x: x[0])
    chosen_frames = sorted(frame_obs[:3], key=lambda x: x[1])
    if not relevant and not chosen_frames and not (type(start_ms) is int and type(end_ms) is int
                                                   and start_ms <= window_end and end_ms >= window_start):
        span = f"{clock(start_ms)}–{clock(end_ms)}" if type(start_ms) is int and type(end_ms) is int else "未知时段"
        return (None, f"已挂载的回放画面片段覆盖 {span}，"
                      f"与第 {minute} 分钟目标时刻 {clock(target_ms)} 前后一分钟不重叠，"
                      "未把其他时段的画面混入本题。")
    if not relevant and not chosen_frames:
        limitations = replay_clip.get("limitations") or "该时段画面未提取到可核对观察。"
        return None, f"回放片段虽覆盖目标时段附近，但未提取到与第 {minute} 分钟相关的画面观察（{limitations}）。"
    relevant.sort(key=lambda item: item[0])
    lines = [f"【回放画面观察 · 仅对应截图时刻可见内容】（目标分钟第 {minute} 分钟，容差前后一分钟）"]
    budget_used = len(lines[0])
    for _, game_ms, joined in chosen_frames:
        line = f"【画面观察】 {clock(game_ms)} 帧：{joined}"
        if budget_used + len(line) + 1 > 1600:
            continue
        lines.append(line)
        budget_used += len(line) + 1
    for t0, t1, text in relevant:
        span = clock(t0) if t0 == t1 else f"{clock(t0)}–{clock(t1)}"
        line = f"【画面观察】 {span}：{text}"
        if budget_used + len(line) + 1 > 1800:
            continue
        lines.append(line)
        budget_used += len(line) + 1
    # 若画面观察明确读出传送/TP 剩余秒数，由 Python 预计算冷却走完的游戏内时刻，避免模型换算 MM:SS。
    tp_ready_seen = set()
    tp_patterns = (
        re.compile(r"(?:传送|TP)[^\d:：]{0,15}(\d{1,3})\s*秒"),
        re.compile(r"(?:传送|TP)[^\d:：]{0,15}(\d{1,3})(?![\d:：])"),
    )
    for _, game_ms, joined in chosen_frames:
        cd_sec = next((int(m.group(1)) for pat in tp_patterns if (m := pat.search(joined))), None)
        if cd_sec is not None and 0 <= cd_sec <= 600 and (game_ms, cd_sec) not in tp_ready_seen:
            tp_ready_seen.add((game_ms, cd_sec))
            ready_ms = game_ms + cd_sec * 1000
            total_s = ready_ms // 1000
            rm, rs = divmod(total_s, 60)
            lines.append(f"【规则推算】按 {clock(game_ms)} 帧画面读到的传送 {cd_sec} 秒简单相加，"
                         f"冷却走完游戏内时刻约为 {clock(ready_ms)}"
                         f"（即 {rm} 分钟 {rs} 秒，纯算术推算，非官方计时器）。")
    limitations = replay_clip.get("limitations")
    if limitations:
        lines.append(f"画面局限：{limitations}")
    return "\n".join(lines), None


def _note_text_by_id(notes) -> dict[str, str]:
    out = {}
    for n in notes or []:
        nid = getattr(n, "id", None) if not isinstance(n, dict) else n.get("id")
        text = getattr(n, "text", "") if not isinstance(n, dict) else n.get("text", "")
        if nid and text:
            out[nid] = text
    return out


def _framework_section(match: Match, minute: int, *, question: str, non_lane: bool, notes,
                       alive_towers: set) -> tuple[str, str] | None:
    """按玩家官方位置、英雄类型与当前阶段精确取方法笔记，组装独立证据块（不依赖语义检索碰运气）。"""
    player_pos = match.player_position
    if non_lane or player_pos not in POS_CN:
        return None
    stage = classify_stage(minute)
    arch_key, basis = classify_archetype(player_pos, match.player_champion_id, question=question)
    arch_text_label = archetype_label(player_pos, arch_key)
    note_map = _note_text_by_id(notes)
    alive_outer = sum(1 for k in alive_towers if k[2] == "OUTER_TURRET") if alive_towers else 0

    tower_note = (
        f"当前存活外塔 {alive_outer} 座，可用来对照实际推进快慢）。" if alive_towers else "未统计外塔存活数）。"
    )
    lines = [
        f"【适用方法框架·按位置×英雄类型×时间阶段精确匹配】本局你为{POS_CN[player_pos]}，"
        f"英雄{_champ_label(match.player_champion_id)}，英雄类型归为「{arch_text_label}」（归类依据：{basis}）；"
        f"第 {minute} 分钟按规则时间分段属{stage['label']}"
        f"（区间 {stage['range_text']}，规则分段非官方字段，" + tower_note
    ]

    assignment = hero_assignment(player_pos, match.player_champion_id)
    hero_note_text = note_map.get(assignment["note_id"]) if assignment else None
    if hero_note_text:
        lines.append(f"【本英雄专属画像】{hero_note_text}")
    else:
        arch_note_id = archetype_note_id(player_pos, arch_key) if arch_key else None
        arch_text = note_map.get(arch_note_id) if arch_note_id else None
        if arch_text:
            lines.append(f"【类型画像·{arch_text_label}】{arch_text}")
        elif arch_key:
            meta = archetype_meta(player_pos, arch_key) or {}
            examples = "、".join(meta.get("examples") or [])
            lines.append(
                f"【类型画像提示】{arch_text_label}常见示例英雄：{examples}；"
                "四维度方法条目可经 macro 子库检索。"
            )
        else:
            lines.append("【类型处理原则】未细分到具体英雄类型时不强行套某类剧本，按该位置通用职责与当前阶段货币判断。")

    pos_stage_text = note_map.get(pos_stage_note_id(player_pos), "")
    stage_part = extract_stage_part(pos_stage_text, stage["key"])
    if stage_part:
        lines.append(f"【{stage['label']}的{POS_CN[player_pos]}重心】{stage_part}")
    else:
        lines.append(f"【{stage['label']}核心账】核心货币：{stage['currency']}；关键动作：{stage['action']}。")

    mismatch_text = note_map.get("ref/macro/stage-mismatch")
    if mismatch_text:
        lines.append(f"【错位信号自检参考·通用方法非本局因果定论】{mismatch_text}")
    lines.append("框架来源：knowledge.json 的 ref/macro 方法论子库（通用经验，仅作打法判断框架，不冒充本局事实）。")
    return f"{match.match_id}@method-frame-{minute}m", "\n".join(lines)


def build_situation(match: Match, minute: int, *, question: str = "", replay_clip: dict | None = None,
                    mode_info: dict | None = None, notes=None) -> dict:
    if match is None:
        return {"error": "需要导入对局时间线才能读取指定分钟局势。"}
    m_clock = _CLOCK_RE.search(question or "")
    if m_clock:
        target_ms = min(7_200_000, (int(m_clock.group(1)) * 60 + int(m_clock.group(2))) * 1000)
    else:
        target_ms = minute * 60_000

    is_rift = match.map_id in (None, 11)
    non_lane = bool(mode_info and mode_info.get("lane_based") is False)
    candidates = list(match.frames)
    def frame_offset(f):
        ts = f.timestamp_ms if f.timestamp_ms is not None else f.minute * 60_000
        return abs(ts - target_ms)

    frame = min(candidates, key=frame_offset, default=None)
    if frame is None or (minute not in {f.minute for f in candidates} and not m_clock):
        max_min = max((f.minute for f in candidates), default=0)
        return {"error": f"缺少 {minute} 分钟的整分钟快照（本局时间线只记录到第 {max_min} 分钟），"
                        f"无法给出该时刻的位置、打野动向或决策依据，不编造超出对局的数据。"}

    frame_ts = frame.timestamp_ms if frame.timestamp_ms is not None else frame.minute * 60_000
    by_pid = {p.participant_id: p for p in match.participants}
    obj_text, alive_towers = _objective_ledger(match, target_ms, minute, is_rift and not non_lane)

    me = by_pid.get(match.player_id or -1)
    my_team = me.team_id if me else next((p.team_id for p in match.participants if p.is_player), None)

    main_lines = [
        f"【第 {minute} 分钟（最近整分钟采样时刻 {clock(frame_ts)}）"
        "位置与技能账本 · 全员位置只代表采样瞬间】"
    ]
    if non_lane and mode_info:
        mode_label = mode_info.get('name') or mode_info.get('label') or '非分路模式'
        main_lines.append(f"【非分路模式说明】本局模式：{mode_label}；"
                          "该地图不设峡谷五路分路与固定打野位，不按分路猜测身份，仅列全员实际坐标与各自经济数据。")
    states = frame.participants_state or {}

    def member_xy(pid: int) -> dict | None:
        st = states.get(str(pid))
        if st is not None and st.position:
            return st.position
        return None

    my_pos = member_xy(match.player_id) if match.player_id is not None else None
    if my_pos is None and frame.position and match.player_id is not None:
        my_pos = frame.position
    my_region = describe_position(my_pos, is_rift=is_rift, alive_towers=alive_towers)
    xy_text = f"({my_pos['x']},{my_pos['y']})" if my_pos else "坐标缺失"

    opp_name = _champ_label(match.opponent_champion_id) if match.opponent_champion_id else "对位对手"
    lane_parts = [f"【官方事实】 你的快照：{frame.player_gold} 金币（累计经济）"]
    if frame.opponent_gold is not None and not non_lane:
        lane_parts.append(f"相对对位对手 {opp_name} 的经济差 {frame.player_gold - frame.opponent_gold:+d} 金币")
    if frame.level is not None:
        lane_parts.append(f"你的等级 {frame.level}")
    if frame.opponent_level is not None:
        lane_parts.append(f"对手等级 {frame.opponent_level}")
    if frame.lane_cs is not None:
        lane_parts.append(f"你的线上补刀 {frame.lane_cs} 刀")
    if frame.opponent_lane_cs is not None:
        lane_parts.append(f"对位线上补刀 {frame.opponent_lane_cs} 刀")
    main_lines.append("，".join(lane_parts) + "。")
    main_lines.append(f"【官方事实】 你位于 {my_region}，坐标 {xy_text}。")

    junglers = [p for p in match.participants if p.position == "JUNGLE"]
    if junglers and states:
        for j in sorted(junglers, key=lambda p: 0 if p.team_id == my_team else 1):
            jp = member_xy(j.participant_id)
            if jp:
                jxy = (jp["x"], jp["y"])
                region = describe_position(jp, is_rift=is_rift, alive_towers=alive_towers)
                st = states.get(str(j.participant_id))
                d_me = _dist(jxy, (my_pos["x"], my_pos["y"])) if my_pos else None
                d_top = round(abs((jxy[0] - jxy[1]) - _TOP_AXIS_D) / math.sqrt(2))
                d_dr = _dist(jxy, _DRAGON_PIT)
                d_he = _dist(jxy, _HERALD_PIT)
                side_tag = "己方打野" if j.team_id == my_team and my_team in (100, 200) else (
                    "敌方打野" if my_team in (100, 200) else _team_side(j.team_id) + "打野")
                dist_me = f"这名打野距你约 {d_me} 单位、" if d_me is not None else ""
                extra = dist_me + f"距上路兵线轴垂直距离约 {d_top} 单位"
                lvl_cs = ""
                if st and st.level is not None:
                    lvl_cs += f"，等级 {st.level}"
                if st and (st.lane_cs is not None or st.jungle_cs is not None):
                    lvl_cs += f"，线上补刀 {(st.lane_cs or 0)} 刀、野区补刀 {(st.jungle_cs or 0)} 刀"
                main_lines.append(
                    f"【官方事实】 {side_tag} {_champ_label(j.champion_id)}（{j.participant_id}号，官方分路 JUNGLE）"
                    f"在 {region}，坐标 ({jxy[0]},{jxy[1]})：{extra}，"
                    f"距小龙坑约 {d_dr} 单位、距先锋大龙坑约 {d_he} 单位{lvl_cs}。"
                )
            else:
                main_lines.append(
                    f"【官方事实】 打野 {_champ_label(j.champion_id)}"
                    f"（{j.participant_id}号）在该分钟帧缺少坐标。"
                )
        j_xys = [member_xy(j.participant_id) for j in sorted(junglers, key=lambda p: 0 if p.team_id == my_team else 1)]
        if len(j_xys) >= 2 and j_xys[0] and j_xys[1]:
            d_between = _dist((j_xys[0]["x"], j_xys[0]["y"]), (j_xys[1]["x"], j_xys[1]["y"]))
            main_lines.append(f"【坐标计算】双方打野在该采样帧彼此直线相距约 {d_between} 单位（由坐标计算得出）。")
    else:
        if non_lane:
            main_lines.append(
                "【口径说明】 本局为非峡谷五路分路模式，不存在固定打野岗位；"
                "不指定谁是打野，可结合下方全员位置判断谁在何处。"
            )
        else:
            missing_reason = (
                "名册缺少官方分路标注，未按补刀或坐标猜测谁是打野"
                if states else "该分钟快照未记录全员坐标（旧测试夹具或缺帧）"
            )
            main_lines.append(f"【官方事实】 无法列出双方打野精确位置：{missing_reason}。")

    other_parts = []
    for team in (100, 200):
        team_members = []
        def _role_key(p):
            return (ROLE_ORDER.index(p.position) if p.position in ROLE_ORDER else 99, p.participant_id)

        ordered = sorted((m for m in match.participants if m.team_id == team), key=_role_key)
        for p in ordered:
            if p.position == "JUNGLE" or p.participant_id == match.player_id:
                continue
            st = states.get(str(p.participant_id))
            pos_xy = st.position if st else None
            role_word = ROLE_LABELS.get(p.position or "", "位置未确认")
            region = describe_position(pos_xy, is_rift=is_rift, alive_towers=alive_towers) if pos_xy else "坐标未记录"
            team_members.append(f"{_champ_label(p.champion_id)}（{role_word}）在{region}")
        if team_members:
            label = "蓝方" if team == 100 else "红方"
            other_parts.append(f"{label}其余队员：" + "、".join(team_members))
    if other_parts:
        main_lines.append("【官方事实】 " + "；".join(other_parts) + "。")

    # 位置代理只给站位与补刀对比，不把它伪装成兵线态势事实
    if is_rift and not non_lane and frame.lane_cs is not None and frame.opponent_lane_cs is not None:
        cs_diff = frame.lane_cs - frame.opponent_lane_cs
        main_lines.append(f"【位置代理】 你的站位在「{my_region}」、线上补刀差 {cs_diff:+d} 刀"
                          "（仅作站位与补刀参考；赛后时间线没有小兵位置，不能据此断定慢推、控线或回推）。")

    main_lines.extend(_spells_lines(match))
    main_text = "\n".join(main_lines)

    sources = {
        f"{match.match_id}@situation-{minute}m": main_text,
        f"{match.match_id}@objectives-{minute}m": obj_text,
    }
    visual_text, visual_note = _visual_lines(replay_clip, target_ms, minute)
    if visual_text:
        vid = f"{match.match_id}@visual-{minute}m"
        sources[vid] = visual_text
    elif visual_note:
        # 未重叠/无画面说明放进资源块末尾，便于模型引用并如实说明缺少画面核验
        sources[f"{match.match_id}@objectives-{minute}m"] += f"\n【画面核验说明】 {visual_note}"

    frame_block = _framework_section(match, minute, question=question, non_lane=non_lane, notes=notes,
                                     alive_towers=alive_towers)
    if frame_block is not None:
        sources[frame_block[0]] = frame_block[1]

    primary_source = f"{match.match_id}@situation-{minute}m"
    result = {
        "source": primary_source,
        "text": main_text,
        "sources": sources,
        "situation_sections": dict(sources),
        "minute": minute,
        "target_ms": target_ms,
        "frame_timestamp_ms": frame_ts,
    }
    if mode_info:
        result["game_mode"] = mode_info
    return result
