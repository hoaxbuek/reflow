from lol_agent.core.config import Settings
from lol_agent.domain.review import Review
from lol_agent.features.review.analysis import _source_groups
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.core.config import ContextConfig
from lol_agent.features.review.service import Service
from lol_agent.tools.registry import review_tools


def _match_dict():
    return {
        "match_id": "990099", "server": "BGP2", "patch": "16.23.840.6595",
        "queue_id": 420, "game_mode": "CLASSIC", "map_id": 11, "player_id": 1,
        "comparison_id": 6, "player_champion_id": 31, "opponent_champion_id": 2,
        "player_position": "TOP", "opponent_position": "TOP",
        "frames": [{"minute": m, "player_gold": 4000 + m * 100, "opponent_gold": 4100 + m * 100,
                    "timestamp_ms": m * 60000} for m in (5, 6, 15)],
        "key_events": [],
        "participants": [
            {"participant_id": 1, "champion_id": 31, "team_id": 100, "is_player": True, "position": "TOP"},
            {"participant_id": 6, "champion_id": 2, "team_id": 200, "position": "TOP"},
        ],
    }


def _opgg_fixture():
    return {"26.24": {
        "patch": "26.24", "patch_line": "26.24",
        "roles": {"chogath": ["TOP"], "olaf": ["TOP"]},
        "matchups": {
            "chogath|TOP|olaf": {"win_rate": "49.22", "games": "386", "label": "劣势", "reliability": "高（≥200场）"},
            "olaf|TOP|chogath": {"win_rate": "50.78", "games": "386", "label": "优势", "reliability": "高（≥200场）"},
        },
        "builds": {},
    }}


def test_web_auto_replay_ref_never_hijacks_normal_or_winrate_questions(tmp_path, monkeypatch):
    monkeypatch.setattr("lol_agent.tools.registry.OPGG_STORE", _opgg_fixture())
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = None
        match = Review(question="x", match=_match_dict()).match
        # 模拟测试或历史片段写入 web-<match_id> 会话记忆
        svc.remember_replay("local", match, "c" * 32, {
            "start_ms": 898_000, "end_ms": 918_000, "limitations": "",
            "observations": [{"text": "测试卡TP冷却数字", "times": [900_000]}],
        })

        # 1. 胜率问题：不能走 replay_timeline 模板，且 OP.GG 胜率卡进入 match_focus 前 2 槽
        r_win = svc.run("local", f"web-{match.match_id}", Review(question="这两个英雄对位胜率如何", match=match))
        assert r_win["evidence"][0]["tool"] == "search_notes"
        assert r_win["evidence"][0].get("matchup_focus") is True
        assert r_win["evidence"][0]["matchup_hits"][0]["id"].startswith("patch-data/")
        assert "测试卡TP冷却数字" not in r_win["answer"]

        # 2. 开局普通问题：不能走 replay_timeline，也不能把测试卡片段混进答案
        r_open = svc.run("local", f"web-{match.match_id}", Review(question="开局应该注意什么", match=match))
        assert r_open["evidence"][0]["tool"] == "search_notes"
        assert "测试卡TP冷却数字" not in r_open["answer"]
        assert not r_open["answer"].startswith("回放对局 ")

        # 3. 真正问回放画面/时间点的问题仍然走 replay_timeline
        r_clip = svc.run("local", f"web-{match.match_id}",
                         Review(question="05:00 的画面里有什么", match=match))
        assert r_clip["evidence"][0]["tool"] == "replay_timeline"
    finally:
        svc.close()


def test_explicit_replay_refs_with_winrate_question_not_forced_to_replay_timeline():
    match = Review(question="x", match=_match_dict()).match
    req = Review(question="这两个英雄对位胜率如何", match=match, replay_refs=["c" * 32])
    assert req.requests_replay_context is False
    req2 = Review(question="06:00 的站位？", match=match, replay_refs=["c" * 32])
    assert req2.requests_replay_context is True
    req3 = Review(question="那6分钟经济呢？", match=match, replay_refs=["c" * 32])
    assert req3.requests_replay_context is True
    req4 = Review(question="15分钟我的经济为什么低？", match=match, replay_refs=["c" * 32])
    assert req4.requests_replay_context is False


def test_minute_level_cs_and_vague_minutes_routing(tmp_path):
    from lol_agent.features.review.nodes import nodes

    match = Review(question="x", match=_match_dict()).match
    node_fns = nodes(None, [], None, None, Settings(tmp_path))
    # 明确 5 分钟问等级/补刀：走 situation_at_minute（拿当分钟快照），不再走赛后 search_notes
    q_cs = Review(question="5分钟到现在我等级和补刀怎么样，接下来该怎么对线？", match=match).model_dump()
    out_cs = node_fns["plan"]({"request": q_cs, "trace": "t"})
    assert "situation_at_minute" in out_cs["plan"]

    # “前几分钟”无具体分钟数字：不能退成 lane_gold 默认 15 分钟
    q_open = Review(question="上单开局前几分钟应该注意什么？", match=match).model_dump()
    out_open = node_fns["plan"]({"request": q_open, "trace": "t"})
    assert out_open["plan"] == ["search_notes"]
    assert "lane_gold" not in out_open["plan"]


def test_winrate_matchup_focus_reaches_quick_rag_top2(tmp_path, monkeypatch):
    monkeypatch.setattr("lol_agent.tools.registry.OPGG_STORE", _opgg_fixture())
    match = Review(question="x", match=_match_dict()).match
    notes = load_notes_for_test(tmp_path)
    tools = review_tools(match, notes, None)
    r = tools.invoke("search_notes", {"query": "这两个英雄对位胜率如何"})
    assert r.get("matchup_focus") is True
    match_src, rag_src = _source_groups({"evidence": [{"tool": "search_notes", "status": "ok", **r}]})
    state = {"request": {"question": "这两个英雄对位胜率如何"}}
    packet = ContextPacket.build(ContextConfig(), "系统提示", state, match_src, rag_src, profile="quick")
    assert "patch-data/" in " ".join(packet.sources.keys())
    opgg_ids = [k for k in packet.sources if k.startswith("patch-data/")]
    assert len(opgg_ids) == 1 and "胜率" in packet.sources[opgg_ids[0]]


def load_notes_for_test(tmp_path):
    return []
