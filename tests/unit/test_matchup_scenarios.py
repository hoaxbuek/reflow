from pathlib import Path

import pytest

from lol_agent.core.config import ContextConfig, Settings
from lol_agent.domain.review import Match, Review
from lol_agent.features.review.analysis import _source_groups
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.features.review.service import Service
from lol_agent.rag.matchup import (build_matchup_hits, champions_in_query, matchup_query_plan)
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.tools.registry import OPGG_STORE, review_tools


@pytest.fixture(scope="module")
def notes():
    return load_review_notes(Path("nonexistent"))


def _match(position="TOP"):
    return Match(match_id="116932148", server="BGP2", patch="16.23.840.6595", queue_id=420,
                 player_id=1, comparison_id=6 if position else None,
                 player_champion_id=31, opponent_champion_id=2 if position else None,
                 player_position=position, opponent_position=position,
                 frames=[{"minute": 15, "player_gold": 7000, "opponent_gold": 7200}])


def test_actual_match_hits_stay_in_match_lane_and_carry_patch_fallback_notice(notes):
    res = review_tools(_match("TOP"), notes, None).invoke("search_notes", {"query": "这个对位该怎么打"})
    mh = res["matchup_hits"]
    matchup_ids = [h["id"] for h in mh if h["id"].startswith("matchup/")]
    assert matchup_ids and all(i.startswith("matchup/TOP/") for i in matchup_ids)
    pd = next(h for h in mh if h["id"].startswith("patch-data/"))
    assert "49.22%" in pd["text"] and "非本局精确补丁" in pd["text"]


def test_actual_match_unknown_position_does_not_fallback_to_roles_zero(notes):
    # 科加斯 roles=['TOP','JUNGLE']，本局位置未知时不能默认取 roles[0] 出胜率或出装。
    m = Match(match_id="M1", server="BGP2", patch="26.24", queue_id=420, player_champion_id=31,
              opponent_champion_id=2, player_position=None, opponent_position=None,
              frames=[{"minute": 10, "player_gold": 5000}])
    res = review_tools(m, notes, None).invoke("search_notes", {"query": "这个对位该怎么打"})
    assert not [h for h in res.get("matchup_hits", []) if h["id"].startswith("patch-")]


def test_hypothetical_other_champion_uses_pair_lane_and_never_mutates_match(notes):
    match = _match("TOP")
    tools = review_tools(match, notes, None)

    res = tools.invoke("search_notes", {"query": "如果对位剑姬怎么打？"})
    assert res["matchup_focus"] is True and "context" not in res and "error" not in res
    assert all(h["text"].startswith("【假设对位参考") for h in res["matchup_hits"])
    assert "matchup/TOP/31-vs-114" in [h["id"] for h in res["matchup_hits"]]
    assert any("50.65%" in h["text"] for h in res["matchup_hits"])
    assert match.comparison_id == 6 and match.opponent_champion_id == 2

    res_d = tools.invoke("search_notes", {"query": "科加斯打诺手怎么办？"})
    assert "matchup/TOP/31-vs-122" in [h["id"] for h in res_d["matchup_hits"]]


def test_hypothetical_explicit_pair_of_two_other_heroes(notes):
    plan = matchup_query_plan("那剑姬打诺手怎么打", player_id=31, opponent_id=2, position="TOP")
    assert plan["kind"] == "hypothetical"
    assert (plan["player_id"], plan["target_id"]) == (114, 122)


def test_hypothetical_without_match_lane_lists_possible_lanes(notes):
    plan = matchup_query_plan("科加斯对杰斯怎么打", player_id=31, opponent_id=2, position=None)
    assert plan["kind"] == "hypothetical" and plan["lane"] is None and plan["lane_source"] == "roles"
    hits = build_matchup_hits(notes, OPGG_STORE, plan, patch="16.23.840.6595")
    matrix_texts = [h["text"] for h in hits if h["id"].startswith("patch-hypo/")]
    assert any("上单" in t and "55.39%" in t for t in matrix_texts)
    assert any("打野" in t and "57.7%" in t for t in matrix_texts)


def test_recommendation_good_and_bad_directions_filter_low_sample(notes):
    tools = review_tools(_match("TOP"), notes, None)
    good = tools.invoke("search_notes", {"query": "科加斯有哪些好对位的英雄"})["matchup_hits"]
    assert len(good) == 1 and good[0]["text"].startswith("【版本对位推荐·非本局事实】")
    t = good[0]["text"]
    assert "武器大师" in t and "56.28%" in t and "716 场" in t
    # 95 场瑞兹与 59 场韦鲁斯样本过低，不得混进默认好对位推荐。
    assert "瑞兹" not in t and "符文法师" not in t and "95 场" not in t
    assert t.index("武器大师") < t.index("未来守护者")

    against = tools.invoke("search_notes", {"query": "对位剑姬有哪些英雄好打"})["matchup_hits"][0]["text"]
    assert "大发明家 黑默丁格" in against and "57.0%" in against and "对 无双剑姬 菲奥娜 胜率" in against

    bad = tools.invoke("search_notes", {"query": "科加斯上单有哪些难打的对位"})["matchup_hits"][0]["text"]
    assert "灵罗娃娃" in bad and "42.91%" in bad
    assert bad.index("灵罗娃娃") < bad.index("山隐之焰")


def test_recommendation_without_match_uses_hero_roles_lanes(notes):
    res = review_tools(None, notes, None).invoke("search_notes", {"query": "科加斯有哪些好对位的英雄"})
    assert res.get("matchup_focus") is True
    text = res["matchup_hits"][0]["text"]
    assert "TOP" in text and "JUNGLE" in text


def test_lane_pool_enumerates_possible_opponents_on_lane(notes):
    res = review_tools(_match("TOP"), notes, None).invoke("search_notes", {"query": "上单科加斯有哪些对位"})
    assert res["matchup_hits"][0]["text"].startswith("【分路对位候选池·非本局事实】")
    assert "62 个对手对位参照" in res["matchup_hits"][0]["text"]


def test_matchup_focus_reaches_quick_context_and_offline_answer(notes, tmp_path):
    res = review_tools(_match("TOP"), notes, None).invoke(
        "search_notes", {"query": "科加斯有哪些好对位的英雄"})
    state = {"request": {"question": "科加斯有哪些好对位的英雄"}, "evidence": [res], "trace": "t"}
    match_src, rag = _source_groups(state)
    assert match_src == {} and next(iter(rag)) == res["matchup_hits"][0]["id"]
    packet = ContextPacket.build(ContextConfig(), "system", state, match_src, rag, profile="quick")
    assert packet.skip_reason is None and res["matchup_hits"][0]["id"] in packet.sources

    svc = Service(Settings(tmp_path))
    try:
        out = svc.run("u", "sgp-matchup-offline",
                      Review(question="科加斯打诺手怎么办？", match=_match("TOP")))
        assert "【假设对位参考" in out["answer"] and "46.54%" in out["answer"]
    finally:
        svc.close()


def test_patch_data_role_keys_normalized_across_mid_adc_support(notes):
    from lol_agent.tools.registry import OPGG_STORE

    roles_all = OPGG_STORE.all_roles_set("26.24")
    assert roles_all == {"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"}
    assert OPGG_STORE.count_matchups("26.24") == 13652

    # 中/下/辅三类过去因 MID/ADC/SUPPORT 键名不匹配而静默查空的场景，现在必须命中 OP.GG 胜率矩阵。
    for lane in ("MIDDLE", "BOTTOM", "UTILITY"):
        m = Match(match_id="L1", server="BGP2", patch="26.24", queue_id=420,
                  player_position=lane, opponent_position=lane,
                  player_champion_id={"MIDDLE": 103, "BOTTOM": 523, "UTILITY": 12}[lane],
                  opponent_champion_id={"MIDDLE": 157, "BOTTOM": 202, "UTILITY": 412}[lane],
                  frames=[{"minute": 10, "player_gold": 5000, "opponent_gold": 5100}])
        res = review_tools(m, notes, None).invoke("search_notes", {"query": "这个对位该怎么打"})
        pd_hits = [h for h in res.get("matchup_hits", []) if h["id"].startswith("patch-data/")]
        assert pd_hits and "胜率" in pd_hits[0]["text"], lane


def test_lane_gold_label_names_opponent_champion():
    m = _match("TOP")
    res = review_tools(m, [], None).invoke("lane_gold", {"minute": 15})
    assert "对位对手" in res["text"] and "指定敌方 6 号" in res["text"]
    assert "对手累计经济 7200 金币" in res["text"]


def test_champion_names_use_title_plus_hero_name_format():
    from lol_agent.tools.registry import CHAMPION_NAMES

    assert CHAMPION_NAMES["2"] == "狂战士 奥拉夫"
    assert CHAMPION_NAMES["31"] == "虚空恐惧 科加斯"
    assert champions_in_query("奥拉夫") == [2]
    assert champions_in_query("狂战士") == [2]
    assert champions_in_query("狂战士 奥拉夫") == [2]


def test_champion_alias_lookup_handles_common_names_and_item_boundaries():
    assert champions_in_query("剑姬") == [114]
    assert champions_in_query("诺手") == [122]
    assert champions_in_query("杰斯") == [126]
    assert champions_in_query("大虫子") == [31]
    assert champions_in_query("这局版本破败王者之刃改了什么？") == []
    assert champions_in_query("炽天使之拥怎么合成") == []
