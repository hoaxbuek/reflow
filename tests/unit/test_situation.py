import pytest

from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.domain.review import Review
from lol_agent.domain.situation import build_situation, describe_position
from lol_agent.features.review.citations import grounded_quantities, unsupported_quantity_facts


def _game():
    positions = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY", "TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    champs = [31, 126, 517, 18, 53, 2, 9, 84, 145, 111]
    spells = [(12, 4), (11, 4), (12, 4), (7, 4), (14, 4), (4, 6), (11, 4), (14, 4), (4, 21), (3, 4)]
    parts = []
    for i in range(10):
        pid = i + 1
        team = 100 if pid <= 5 else 200
        parts.append({
            "participantId": pid, "teamId": team, "championId": champs[i],
            "teamPosition": positions[i], "individualPosition": positions[i],
            # 故意给 1 号（实际 TOP）旧 timeline.lane=JUNGLE：验证不拿它猜打野
            "timeline": {"lane": "JUNGLE" if pid in (1, 6) else positions[i].replace("MIDDLE", "MID")},
            "spell1Id": spells[i][0], "spell2Id": spells[i][1],
            "stats": {"goldEarned": 10000, "perk0": 8347 if pid == 7 else 8437, "perk1": 8005,
                      "perk2": 8008, "perk3": 8014, "perk4": 9105, "perk5": 9111},
        })
    return {"gameId": 990001, "platformId": "BGP2", "gameVersion": "16.23.840.6595",
            "queueId": 420, "gameMode": "CLASSIC", "mapId": 11, "participants": parts}


def _pf(pos_xy, gold, level, cs, jcs=0):
    return {"position": {"x": pos_xy[0], "y": pos_xy[1]}, "totalGold": gold, "currentGold": 300,
            "level": level, "minionsKilled": cs, "jungleMinionsKilled": jcs, "xp": 10000}


def _frames():
    f10 = {
        "timestamp": 600_000,
        "participantFrames": {str(i): _pf((7000, 7000), 4000 + i * 100, 9, 60, 40) for i in range(1, 11)},
        "events": [],
    }
    positions15 = {
        1: (1358, 11989), 2: (7732, 5299), 3: (7690, 6628), 4: (13167, 3228), 5: (11042, 1327),
        6: (2595, 12586), 7: (8186, 5671), 8: (7210, 7179), 9: (12060, 2122), 10: (11736, 2051),
    }
    f15 = {
        "timestamp": 900_300,
        "participantFrames": {str(i): _pf(positions15[i], 5000 + i * 100, 12 if i in (1, 6) else 10,
                                         107 if i == 1 else (122 if i == 6 else 80),
                                         96 if i == 2 else (109 if i == 7 else 0))
                              for i in range(1, 11)},
        # 故意放进 15:05 的击杀：验证按事件自身 timestamp <= 900000 过滤，不被帧内列表误导
        "events": [{"type": "ELITE_MONSTER_KILL", "timestamp": 905_000, "killerId": 7,
                    "monsterType": "DRAGON", "monsterSubType": "FIRE_DRAGON", "teamId": 0,
                    "position": {"x": 9850, "y": 4450}}],
    }
    f16 = {
        "timestamp": 960_000,
        "participantFrames": {str(i): _pf(positions15[i], 6000 + i * 100, 12, 120, 0) for i in range(1, 11)},
        "events": [],
    }
    events_frame = {
        "timestamp": 599_000, "participantFrames": {},
        "events": [
            {"type": "ELITE_MONSTER_KILL", "timestamp": 400_000, "killerId": 7, "teamId": 0,
             "monsterType": "DRAGON", "monsterSubType": "EARTH_DRAGON", "position": {"x": 9850, "y": 4450}},
            {"type": "ELITE_MONSTER_KILL", "timestamp": 512_000, "killerId": 7, "teamId": 0,
             "monsterType": "HORDE", "monsterSubType": "", "position": {"x": 4686, "y": 9644}},
            {"type": "ELITE_MONSTER_KILL", "timestamp": 744_000, "killerId": 7, "teamId": 0,
             "monsterType": "DRAGON", "monsterSubType": "WATER_DRAGON", "position": {"x": 9850, "y": 4450}},
            # 15:55 红方上路外塔被蓝方你（1号）拆掉：BUILDING_KILL 的 teamId 是塔所属方 200
            {"type": "BUILDING_KILL", "timestamp": 955_000, "killerId": 1, "teamId": 200,
             "buildingType": "TOWER_BUILDING", "towerType": "OUTER_TURRET", "laneType": "TOP_LANE",
             "position": {"x": 4318, "y": 13875}},
        ],
    }
    return [f10, f15, f16, events_frame]


def _match():
    game = _game()
    player = next(p for p in game["participants"] if p["participantId"] == 1)
    return review_match(game, player, _frames(), opponent_id=6, allow_solo=True)


def test_map_region_landmarks_and_non_rift_guard():
    assert "蓝方泉水" in describe_position({"x": 400, "y": 400})
    assert "红方泉水" in describe_position({"x": 14500, "y": 14500})
    assert "小龙坑" in describe_position({"x": 9850, "y": 4450})
    assert "先锋" in describe_position({"x": 4650, "y": 9900})
    assert "上路" in describe_position({"x": 1358, "y": 11989})
    assert "下路" in describe_position({"x": 13167, "y": 3228})
    assert "非峡谷地图" in describe_position({"x": 1358, "y": 11989}, is_rift=False)


def test_situation_uses_official_jungle_not_timeline_lane_and_exact_cutoff():
    m = _match()
    out = build_situation(m, 15)
    main = out["situation_sections"][out["source"]]
    obj = out["situation_sections"][f"{m.match_id}@objectives-15m"]
    # 打野是 2 号和 7 号，绝不能把 1 号（你，timeline.lane=JUNGLE）当成打野
    assert "己方打野" in main and "敌方打野" in main
    j_lines = [line for line in main.splitlines() if "官方分路 JUNGLE" in line]
    assert len(j_lines) == 2 and "（2号" in j_lines[0] and "（7号" in j_lines[1]

    # 15:00 整点严格截断：15:05 火龙和 15:55 红方上路外塔都不能算进去
    assert "红方 2 条" in obj and "土龙" in obj and "水龙" in obj and "火龙" not in obj
    assert "【坐标计算】双方打野在该采样帧彼此直线相距约" in main
    assert "红方上路外塔仍在" in obj
    assert "虚空巢虫已记录击杀 1 只（蓝方 0 只、红方 1 只）" in obj

    out16 = build_situation(m, 16)
    obj16 = out16["situation_sections"][f"{m.match_id}@objectives-16m"]
    assert "红方上路外塔已于 15:55 被摧毁" in obj16 and "红方 3 条" in obj16

    # 召唤师技能：你给传送+闪现，对面奥拉夫是闪现+幽灵疾步；7号带星界洞悉
    assert "传送+闪现" in main and "星界洞悉" in main
    assert "基础冷却" in main and ("无法确认任何人此刻剩余冷却" in main or "无法据此断定当前技能" in main)


def test_situation_quantities_grounded_and_hallucinated_cd_rejected():
    m = _match()
    out = build_situation(m, 15)
    sources = out["situation_sections"]
    main_id = out["source"]
    ok_text = f"你带传送和闪现，传送基础冷却是 300 秒，但这只是基础冷却 [{main_id}]"
    assert grounded_quantities(ok_text, sources, {main_id})
    bad_text = f"你此刻传送只剩 45 秒就能转好 [{main_id}]"
    assert unsupported_quantity_facts(bad_text, sources, {main_id})


def test_visual_fusion_only_overlapping_window():
    m = _match()
    overlapping_clip = {
        "start_ms": 895_000, "end_ms": 910_000, "limitations": "小地图右下角被小部件遮挡",
        "frame_observations": [
            {"game_ms": 901_000, "observations": ["玩家自身传送图标显示 45 秒冷却读数", "己方小兵压到敌方上路外塔前"]},
            {"game_ms": 306_000, "observations": ["05:06 的旧画面不该混入"]},
        ],
        "observations": [{"text": "河道有敌方可见头像", "times": [902_000]}],
    }
    out = build_situation(m, 15, replay_clip=overlapping_clip)
    vkey = f"{m.match_id}@visual-15m"
    assert vkey in out["situation_sections"]
    vtext = out["situation_sections"][vkey]
    assert "45 秒" in vtext and "河道有敌方可见头像" in vtext and "05:06 的旧画面不该混入" not in vtext
    # 901_000ms（15:01）+ 45 秒 = 946 秒 = 15 分钟 46 秒（15:46），由 Python 预计算给出
    assert "15:46（即 15 分钟 46 秒" in vtext
    # 画面里的 45 秒只有引用画面来源才通过数值门禁，引用主账本来源不通过
    assert grounded_quantities(f"画面显示 15 分钟前后传送剩余 45 秒 [{vkey}]", out["situation_sections"], {vkey})
    bad_ref = out["source"]
    assert not grounded_quantities(
        f"画面显示 15 分钟前后传送剩余 45 秒 [{bad_ref}]", out["situation_sections"], {bad_ref}
    )

    non_overlap = {"start_ms": 300_000, "end_ms": 312_000, "limitations": "",
                   "observations": [{"text": "早期兵线", "times": [305_000]}]}
    out2 = build_situation(m, 15, replay_clip=non_overlap)
    assert f"{m.match_id}@visual-15m" not in out2["situation_sections"]
    assert "不重叠" in out2["situation_sections"][f"{m.match_id}@objectives-15m"]


@pytest.mark.parametrize(("q", "expected"), [
    ("15分钟双方打野在哪？", True),
    ("15分钟我该不该TP支援下路？", True),
    ("15分钟能不能动先锋？", True),
    ("16:20 对面打野位置和我该单带还是打团", True),
    ("15分钟经济差多少？", False),
    ("15 分钟我落后多少经济？", False),
    ("上单传送和边线节奏怎么判断", False),
    ("10到15分钟有哪些小龙击杀？", False),
    ("15分钟团队经济出现反超", False),
    ("小龙几分钟刷新？", False),
])
def test_requests_situation_routing_matrix(q, expected):
    r = Review(question=q, match=_match())
    assert r.requests_situation is expected
    # 模拟图内序列化往返：默认 minute 字段会进入 dict，requests_situation 也不能被它带偏
    r2 = Review.model_validate(r.model_dump())
    assert r2.requests_situation is expected


def test_situation_without_official_positions_never_guesses_jungler():
    game = _game()
    for p in game["participants"]:
        p["teamPosition"] = ""
        p["individualPosition"] = ""
        # 只给 timeline.lane 也不能冒充官方打野
    player = next(p for p in game["participants"] if p["participantId"] == 1)
    m = review_match(game, player, _frames(), opponent_id=6, allow_solo=True)
    assert not any(p.position == "JUNGLE" for p in m.participants)
    out = build_situation(m, 15)
    main = out["situation_sections"][out["source"]]
    assert "未按补刀或坐标猜测谁是打野" in main and "官方分路 JUNGLE）在" not in main
