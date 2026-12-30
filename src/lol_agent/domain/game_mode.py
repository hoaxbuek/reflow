from decimal import Decimal

from lol_agent.domain.knowledge_base import LIBRARIES
from lol_agent.domain.review import Match
from lol_agent.domain.swings import analyze

QUEUE_NAMES = {
    400: "普通征召",
    420: "单双排",
    430: "普通自选",
    440: "灵活组排",
    450: "极地大乱斗",
    480: "快速匹配",
    490: "快速匹配",
    700: "冠军杯赛",
    720: "ARAM 冠军杯",
    900: "无限乱斗",
    1700: "斗魂竞技场",
    2400: "海克斯大乱斗",
}

_RANKED = {4, 6, 420, 440}
_NORMAL = {2, 14, 400, 430, 480, 490}
_ARAM = {65, 100, 450, 720, 2400}
_SPECIAL = {900, 1700}
_ROLE_LABELS = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "射手", "UTILITY": "辅助"}


def describe_mode(queue_id=None, game_mode=None, map_id=None, game_type=None) -> dict:
    if game_type == "CUSTOM_GAME" or queue_id == 0:
        return {"key": "custom", "label": "自定义", "name": "自定义对局", "lane_based": False}
    if queue_id in _SPECIAL or game_mode in {"URF", "BRAWL", "NEXUSBLITZ", "CHERRY"}:
        return {
            "key": "special",
            "label": "特殊模式",
            "name": QUEUE_NAMES.get(queue_id, game_mode or "特殊模式"),
            "lane_based": False,
        }
    if queue_id in _ARAM or map_id in (12, 14) or (map_id is None and game_mode == "ARAM"):
        name = QUEUE_NAMES.get(queue_id, "极地大乱斗")
        return {"key": "aram", "label": "大乱斗模式", "name": name, "lane_based": False}
    if queue_id in _RANKED or queue_id == 700:
        name = QUEUE_NAMES.get(queue_id, "排位")
        return {"key": "ranked", "label": "排位模式", "name": name, "lane_based": True}
    if queue_id in _NORMAL or (map_id == 11 and game_mode in (None, "CLASSIC", "SWIFTPLAY")):
        name = QUEUE_NAMES.get(queue_id, "普通匹配")
        return {"key": "normal", "label": "匹配模式", "name": name, "lane_based": True}
    return {
        "key": "unknown",
        "label": "未识别模式",
        "name": QUEUE_NAMES.get(queue_id, f"队列 {queue_id}" if queue_id is not None else "模式未知"),
        "lane_based": None,
    }


def mode_statement(info: dict, library: str | None = None, *, picked_augments: bool = False) -> str:
    alias = "（ARAM: Mayhem）" if info["name"] == "海克斯大乱斗" else ""
    base = f"本局模式为{info['label']}（{info['name']}{alias}）"
    if info["key"] == "aram":
        text = base + (
            "。复盘规则：不分析分路对线、线上压刀或传统排位插眼视野；补刀只作收入参考。主看团队击杀与阵亡交换、"
            "个人阵亡后再进场、英雄伤害/承伤、团队经济变化与下一波行动。高伤害不自动等于胜利贡献，承伤高也不自动等于打得好。"
        )
        if info["name"] == "海克斯大乱斗" or library == "aram_mayhem":
            if picked_augments:
                text += ("本局玩家已选强化已在「本局已选强化」来源块给出（客户端赛后战绩官方事实），可直接引用点评，"
                         "不要再说未核对本局强化；但强化触发过程不在时间线中，101 胜率是版本聚合而非本局胜率。")
            else:
                text += "本局海克斯强化选项未从时间线读取时必须声明未核对强化，不得把表现归因于某个强化。"
        text += (
            "训练判断条件不要自造秒数、人数、次数或比例阈值，改用队友是否到位、是否首次接触、"
            "撤退路线是否受阻等可观察条件。"
        )
    elif info["key"] == "ranked":
        text = base + (
            "。复盘规则：优先分析已确认位置的同分钟经济/补刀、装备节点和线权转化；位置未确认时才退到个人/全队。"
            "把分线选择与中后期资源、击杀事件连接起来，原因候选必须说明验证方法。"
        )
    elif info["key"] == "normal":
        text = base + (
            "。复盘规则：关注个人节奏、团队经济与可改进选择，不评价排位强度；有确认位置可参考同位置数据，"
            "没有确认就不做分路评价，结论落到下一局能执行的一个动作。"
        )
    elif info["key"] == "custom":
        text = (
            base
            + "。这是自定义对局，不套用普通匹配或排位的外部强度评价，只做本局证据内的分析，并先说明自定义规则是否已知。"
        )
    else:
        text = (
            base
            + "。这是特殊或未完全识别的模式，不默认套用分路对位；先列出该模式已知和缺失的规则，再按可核对数据分析。"
        )
    if library in LIBRARIES:
        text += "\n" + LIBRARIES[library]["checklist"]
    return text


def _fmt_seconds(ms: int) -> str:
    value = Decimal(ms) / Decimal(1000)
    return format(value.normalize(), "f")


def _clock_ms(ms: int) -> str:
    sec = max(0, int(ms // 1000))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _combat_counts(match: Match) -> tuple[int, int, int, int, int]:
    participants = {p.participant_id: p.team_id for p in match.participants}
    own_team = participants.get(match.player_id)
    kills = assists = deaths = team_kills = team_deaths = 0
    for event in match.key_events:
        if event.kind != "CHAMPION_KILL":
            continue
        victim_team = participants.get(event.victim_id)
        killer_team = participants.get(event.killer_id)
        if (
            victim_team is not None
            and victim_team != own_team
            and (killer_team == own_team or event.team_id == own_team)
        ):
            team_kills += 1
        if victim_team is not None and victim_team == own_team:
            team_deaths += 1
        if event.killer_id == match.player_id:
            kills += 1
        if match.player_id in (event.assisting_ids or []):
            assists += 1
        if event.victim_id == match.player_id:
            deaths += 1
    return kills, assists, deaths, team_kills, team_deaths


def _objective_counts(match: Match) -> tuple[int, int, int]:
    kills = sum(1 for e in match.key_events if e.kind == "CHAMPION_KILL")
    buildings = sum(1 for e in match.key_events if e.kind == "BUILDING_KILL")
    monsters = sum(1 for e in match.key_events if e.kind == "ELITE_MONSTER_KILL")
    return kills, buildings, monsters


def _swing_facts(match: Match, scope: str = "team") -> list[str]:
    if not match.gold_points:
        return []
    swings = analyze(match, scope)
    if not isinstance(swings, dict):
        return []
    facts = []
    largest = swings.get("largest")
    if isinstance(largest, dict) and all(largest.get(k) is not None for k in ("before", "after")):
        facts.append(f"最大团队经济相邻变化 {largest['before']:+d} → {largest['after']:+d} 金币")
    crossings = swings.get("crossings")
    if isinstance(crossings, list):
        facts.append(f"团队领先方变化 {len(crossings)} 次")
    # gold_points 可能来自外部导入，顺序不保证；与 analyze 一致按时间戳取末帧。
    last_point = sorted(match.gold_points, key=lambda point: point.timestamp_ms)[-1]
    last_delta = last_point.team_delta
    if last_delta is not None:
        facts.append(f"末帧团队经济差 {last_delta:+d} 金币")
    return facts


def aram_review_context(match: Match, info: dict) -> dict:
    kills, assists, deaths, team_kills, team_deaths = _combat_counts(match)
    player_death_times = sorted(
        e.timestamp_ms for e in match.key_events if e.kind == "CHAMPION_KILL" and e.victim_id == match.player_id
    )
    parts = [
        (
            f"参与击杀 {kills} 次（全队击杀 {team_kills} 次），助攻 {assists} 次，个人阵亡 {deaths} 次（全队阵亡 "
            f"{team_deaths} 次）"
        )
    ]
    if len(player_death_times) >= 2:
        gaps = [b - a for a, b in zip(player_death_times, player_death_times[1:])]
        if len(gaps) == 1:
            parts.append(f"相邻两次阵亡间隔为 {_fmt_seconds(gaps[0])} 秒（单个间隔观测值，不直接代表长短好坏）")
        else:
            parts.append(
                (
                    f"相邻阵亡间隔最小观测值 {_fmt_seconds(min(gaps))} 秒、最大观测值 {_fmt_seconds(max(gaps))} "
                    f"秒（客观差值，不直接代表长短好坏）"
                )
            )
    elif player_death_times:
        parts.append(f"首次个人阵亡发生在 {_clock_ms(player_death_times[0])}（时间线标记）")
    else:
        parts.append("时间线未记录到个人阵亡事件")
    performance = match.player_performance
    if performance:
        parts.append(
            f"累计经济 {performance.gold_earned} 金币" if performance.gold_earned is not None else "累计经济缺失"
        )
        parts.append(
            f"英雄伤害 {performance.damage_to_champions} 点伤害"
            if performance.damage_to_champions is not None
            else "英雄伤害缺失"
        )
        parts.append(
            f"承受伤害 {performance.damage_taken} 点伤害" if performance.damage_taken is not None else "承受伤害缺失"
        )
        last_ms = max(
            max((p.timestamp_ms for p in match.gold_points), default=0),
            max(player_death_times, default=0),
            max((f.timestamp_ms or 0 for f in match.frames), default=0),
        )
        if last_ms > 0 and performance.damage_to_champions is not None:
            parts.append(f"分均伤害 {round(performance.damage_to_champions / (last_ms / 60000))} 点伤害")
    parts.extend(_swing_facts(match, "team"))
    is_mayhem = info.get("name") == "海克斯大乱斗"
    label = "海克斯大乱斗复盘指标" if is_mayhem else f"{info.get('name', '大乱斗')}复盘指标"
    if is_mayhem:
        me = next((p for p in match.participants if p.is_player), None)
        if me is None and match.player_id is not None:
            me = next((p for p in match.participants if p.participant_id == match.player_id), None)
        if me is not None and me.augment_ids:
            parts.append("本局玩家已选强化槽位已读取（名称与效果见本局已选强化来源块），强化触发过程数据未从时间线读取")
        else:
            parts.append("本局海克斯强化选项与触发数据未从客户端时间线读取")
    return {
        "kind": "mode",
        "label": label,
        "source": f"{match.match_id}@mode-review",
        "text": "；".join(parts) + "。",
    }


def mode_review_context(match: Match, info: dict, library: str | None) -> dict | None:
    """Deterministic, citable mode-specific metrics with no invented thresholds."""
    if match is None:
        return None
    if library in ("aram", "aram_mayhem"):
        info = {**info, "name": "海克斯大乱斗" if library == "aram_mayhem" else info.get("name", "极地大乱斗")}
        return aram_review_context(match, info)

    kills, assists, deaths, team_kills, team_deaths = _combat_counts(match)
    k_events, b_events, m_events = _objective_counts(match)
    perf = match.player_performance

    if library == "ranked":
        parts = [
            (
                f"复盘位置为{_ROLE_LABELS.get(match.player_position, '未确认位置')}（"
                f"{'已确认对位' if match.comparison_id else '未确认对位'}）"
            )
        ]
        by_minute = {f.minute: f for f in match.frames}
        chosen = [m for m in (10, 15) if m in by_minute]
        if not chosen and match.frames:
            chosen = [max(by_minute)]
        for minute in chosen[:2]:
            frame = by_minute[minute]
            snap = f"{minute} 分钟个人累计经济 {frame.player_gold} 金币"
            if frame.opponent_gold is not None and match.comparison_id is not None:
                snap += f"、对位经济差 {frame.player_gold - frame.opponent_gold:+d} 金币"
            total_cs = None
            if frame.lane_cs is not None or frame.jungle_cs is not None:
                total_cs = (frame.lane_cs or 0) + (frame.jungle_cs or 0)
                snap += f"、个人补刀 {total_cs} 刀"
            if frame.level is not None:
                snap += f"、等级 {frame.level} 级"
            parts.append(snap)
        if perf and perf.damage_to_champions is not None:
            parts.append(f"赛后个人英雄伤害 {perf.damage_to_champions} 点伤害")
        if perf and perf.vision_score is not None and match.player_position in ("UTILITY", "JUNGLE"):
            parts.append(f"赛后视野得分 {perf.vision_score}")
        parts.append(f"时间线记录英雄击杀 {k_events} 次、建筑摧毁 {b_events} 次、大型野怪击杀 {m_events} 次")
        return {
            "kind": "mode",
            "label": "排位复盘指标",
            "source": f"{match.match_id}@mode-review",
            "text": "；".join(parts) + "。",
        }

    if library == "normal":
        parts = [
            (
                f"个人参与击杀 {kills} 次（全队击杀 {team_kills} 次）、助攻 {assists} 次、阵亡 {deaths} 次（全队阵亡 "
                f"{team_deaths} 次）"
            )
        ]
        parts.extend(_swing_facts(match, "team"))
        if perf and perf.damage_to_champions is not None:
            parts.append(f"赛后个人英雄伤害 {perf.damage_to_champions} 点伤害")
        if perf and perf.gold_earned is not None:
            parts.append(f"赛后个人累计经济 {perf.gold_earned} 金币")
        parts.append("以上仅描述本局节奏与选择事实，不作排位强度评价")
        return {
            "kind": "mode",
            "label": "普通匹配复盘指标",
            "source": f"{match.match_id}@mode-review",
            "text": "；".join(parts) + "。",
        }

    if library is None:
        label = f"{info.get('name', '特殊模式')}数据边界"
        return {
            "kind": "mode",
            "label": label,
            "source": f"{match.match_id}@mode-review",
            "text": (
                f"本局属于{info.get('label')}（{info.get('name')}），不在排位、普通匹配或大乱斗专属知识库范围内；"
                f"时间线记录英雄击杀 {k_events} 次、建筑摧毁 {b_events} 次、大型野怪击杀 {m_events} 次，"
                f"个人击杀 {kills} 次、阵亡 {deaths} 次。机制原因需结合该模式具体规则与回放核对，不套用峡谷分路知识。"
                "边界约束：本模式时间线未提供技能冷却、复活或行动间隔的秒数依据，也未提供比例阈值；"
                "训练建议只写可观察条件（如队友是否到位、是否首次接触、撤退路线是否受阻），"
                "不应给出具体秒数、次数或百分比阈值。"
            ),
        }
    return None
