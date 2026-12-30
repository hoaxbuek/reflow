from unittest.mock import Mock

from lol_agent.core.config import Settings
from lol_agent.domain.review import Review
from lol_agent.domain.situation import build_situation
from lol_agent.features.review.nodes import nodes
from lol_agent.features.review.service import Service
from lol_agent.rag.matchup import matchup_query_plan
from lol_agent.rag.retrieval import load_review_notes


def _match():
    m = Review(question="x", match={
        "match_id": "992001", "server": "BGP2", "patch": "16.23.840.6595",
        "queue_id": 420, "game_mode": "CLASSIC", "map_id": 11, "player_id": 1,
        "comparison_id": 6, "player_champion_id": 31, "opponent_champion_id": 2,
        "player_position": "TOP", "opponent_position": "TOP",
        "frames": [
            {"minute": m_, "player_gold": 5000 + m_ * 100, "opponent_gold": 5200 + m_ * 120,
             "timestamp_ms": m_ * 60000} for m_ in range(1, 30)
        ],
        "key_events": [],
    }).match
    return m


def test_b16_disadvantage_mismatch_signal_routes_situation_with_mismatch_frame(tmp_path):
    m = _match()
    req = Review(question="25分钟我现在劣势这么大，按错位信号该怎么调整打法", match=m)
    assert req.requests_situation is True
    out = nodes(None, [], None, None, Settings(tmp_path))["plan"]({"request": req.model_dump(), "trace": "t"})
    assert "situation_at_minute" in out["plan"]

    notes = load_review_notes(Settings.load().data_dir)
    r = build_situation(m, 25, notes=notes)
    ftext = next(v for k, v in r["situation_sections"].items() if "@method-frame-" in k)
    assert "错位信号" in ftext and "前期逆风" in ftext


def test_b17_hypothetical_with_minute_and_exclusion_not_hijacked_by_situation(tmp_path):
    m = _match()
    q = "如果我15分钟对位的是剑魔而不是奥拉夫，我该怎么打？"
    req = Review(question=q, match=m)
    assert req.asks_hypothetical_matchup is True
    assert req.requests_situation is False

    out = nodes(None, [], None, None, Settings(tmp_path))["plan"]({"request": req.model_dump(), "trace": "t"})
    assert out["plan"] == ["search_notes"]

    # 假设对象必须是科加斯(31) 对 剑魔(266)，而不是把被排除的奥拉夫(2)拼进来
    plan = matchup_query_plan(q, player_id=31, opponent_id=2, position="TOP")
    assert plan is not None and plan["kind"] == "hypothetical"
    assert plan["player_id"] == 31 and plan["target_id"] == 266

    # 没写“而不是”时普通本局对位怎么打仍走正常路径
    q_normal = "15分钟本局这个对位怎么打？"
    assert Review(question=q_normal, match=m).asks_hypothetical_matchup is False


def test_b19_follow_up_inherits_situation_only_after_situation_tool(tmp_path):
    m = _match()
    node_fns = nodes(None, [], None, None, Settings(tmp_path))
    # 上一轮是 situation_at_minute -> “那20分钟呢？”继承局势账本
    req = Review(question="那20分钟呢？", match=m, minute=20)
    out = node_fns["plan"]({
        "request": req.model_dump(), "trace": "t",
        "evidence": [{"tool": "situation_at_minute", "status": "ok", "text": "..."}],
    })
    assert out["plan"] == ["situation_at_minute"]

    # 上一轮是 lane_gold -> 仍走 lane_gold（不影响老上下文测试）
    out2 = node_fns["plan"]({
        "request": req.model_dump(), "trace": "t",
        "evidence": [{"tool": "lane_gold", "status": "ok", "text": "..."}],
    })
    assert out2["plan"] == ["lane_gold"]

    # 追问明确切回经济指标时不继承
    req_econ = Review(question="那20分钟经济呢？", match=m, minute=20)
    out3 = node_fns["plan"]({
        "request": req_econ.model_dump(), "trace": "t",
        "evidence": [{"tool": "situation_at_minute", "status": "ok", "text": "..."}],
    })
    assert "situation_at_minute" not in out3["plan"]


def test_b20_beyond_match_duration_no_model_call_and_clear_message(tmp_path):
    m = _match()
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = Mock()
        r = svc.run("u", "s-beyond", Review(question="35分钟我该出肉还是输出？双方打野在哪", match=m))
        assert "模型本轮未产出" not in r["answer"]
        assert "只记录到第 29 分钟" in r["answer"]
        assert svc.chat.mock_calls == []  # 明确缺快照时不调用模型空转
    finally:
        svc.close()


def test_b22_gold_swings_uses_deterministic_tool_output_without_llm(tmp_path):
    m = _match()
    # 添加 team_delta 交替制造经济反超帧
    from lol_agent.domain.review import GoldPoint
    m.gold_points = [
        GoldPoint(timestamp_ms=60_000 * (i + 1), team_delta=(300 if i % 2 == 0 else -300), personal_delta=100 * i)
        for i in range(12)
    ]
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = Mock()
        r = svc.run("u", "s-swings", Review(question="这局有哪些经济反超？转折点在哪", match=m))
        assert [e["tool"] for e in r["evidence"]] == ["gold_swings"]
        assert svc.chat.mock_calls == []
        assert "领先方变化" in r["answer"]
        assert "模型本轮未产出" not in r["answer"]
    finally:
        svc.close()


def test_non_rift_kiwi_ledger_has_no_canyon_spawn_rules(tmp_path):
    m = Review(question="x", match={
        "match_id": "11610751832", "server": "HN1", "patch": "16.24.848.5056",
        "queue_id": 2400, "game_mode": "KIWI", "map_id": 12, "player_id": 7,
        "player_champion_id": 114, "frames": [
            {"minute": 10, "player_gold": 6000, "timestamp_ms": 600_000, "participants_state": {
                str(i): {"position": {"x": 7000, "y": 7000}, "level": 11, "total_gold": 5000 + i * 100}
                for i in range(1, 11)
            }},
        ],
        "participants": [
            {"participant_id": i, "champion_id": 100 + i, "team_id": 100 if i <= 5 else 200, "is_player": i == 7}
            for i in range(1, 11)
        ],
        "key_events": [],
    }).match
    out = build_situation(m, 10, mode_info={"lane_based": False, "name": "海克斯大乱斗"})
    sections = out["situation_sections"]
    joined = "\n".join(sections.values())
    assert "常规首刷" not in joined and "20 分钟" not in joined and "大龙常规" not in joined
    assert "不按峡谷" in joined or "非峡谷地图" in joined
    assert not any("@method-frame-" in k for k in sections)  # 非峡谷不挂分路英雄画像
    assert "不存在固定打野岗位" in joined


def test_follow_up_inheritance_via_history_when_evidence_pre_reset(tmp_path):
    m = _match()
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = None
        r1 = svc.run("u", "chain-hist", Review(question="15分钟双方打野在哪？", match=m))
        assert r1["evidence"][0]["tool"] == "situation_at_minute"
        r2 = svc.run("u", "chain-hist", Review(question="那20分钟呢？", reuse_match=True))
        assert r2["evidence"][0]["tool"] == "situation_at_minute"
    finally:
        svc.close()
