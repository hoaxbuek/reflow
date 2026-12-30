import pytest

from lol_agent.features.review.citations import grounded_quantities
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.rag.retrieval import load_notes, load_review_notes
from lol_agent.tools.registry import review_tools

NOTES = load_review_notes(None)


def _match(queue_id, **overrides):
    base = {
        "match_id": f"M-{queue_id or 'unk'}", "server": "HN1", "patch": "16.24",
        "queue_id": queue_id, "player_id": 1, "comparison_id": 6, "player_position": "UTILITY",
        "frames": [
            {"minute": 10, "player_gold": 5000, "opponent_gold": 5200, "level": 9, "lane_cs": 20,
             "jungle_cs": 0, "timestamp_ms": 600_000},
            {"minute": 15, "player_gold": 8200, "opponent_gold": 8600, "level": 11, "lane_cs": 31,
             "jungle_cs": 0, "timestamp_ms": 900_000},
        ],
        "player_performance": {"gold_earned": 11000, "damage_to_champions": 18000, "vision_score": 45},
    }
    base.update(overrides)
    from lol_agent.domain.review import Match
    return Match.model_validate(base)


def test_knowledge_file_has_symmetric_native_folders_and_explicit_modes():
    raw = __import__("json").loads(knowledge_json_path().read_text("utf-8"))
    # 基础库 8282 条；经人工审核的攻略草稿会以 mode/<库>/guide-<slug> 追加扩展。
    assert len(raw) >= 8282
    assert len({r["id"] for r in raw}) == len(raw)
    for lib in ("ranked", "normal", "aram", "aram_mayhem"):
        assert sum(r["id"].startswith(f"mode/{lib}/") for r in raw) >= 18
    # Chunking preserves modes membership on every emitted note/chunk.
    loaded = load_notes(knowledge_json_path())
    assert loaded and all(isinstance(n.modes, list) and n.modes for n in loaded)


@pytest.mark.parametrize(("queue_id", "lib", "label", "forbidden_prefixes"), [
    (420, "ranked", "排位知识库", ("mode/normal/", "mode/aram")),
    (440, "ranked", "排位知识库", ("mode/normal/", "mode/aram")),
    (400, "normal", "普通匹配知识库", ("mode/ranked/", "mode/aram")),
    (490, "normal", "普通匹配知识库", ("mode/ranked/", "mode/aram")),
    (450, "aram", "经典大乱斗知识库", ("mode/aram_mayhem/", "mode/ranked/", "mode/normal/", "role/")),
    (2400, "aram_mayhem", "海克斯大乱斗知识库", ("mode/ranked/", "mode/normal/", "role/")),
])
def test_named_library_hard_routing_and_zero_lane_or_foreign_native_leaks(queue_id, lib, label, forbidden_prefixes):
    match = _match(queue_id, game_mode="ARAM" if lib.startswith("aram") else "CLASSIC")
    tools = review_tools(match, NOTES, None)
    queries = ["这局该怎么复盘，最值得先改什么？", "复盘节奏和团队配合", "视野和补刀怎么看", "装备与强化怎么处理"]
    for q in queries:
        res = tools.invoke("search_notes", {"query": q})
        assert "code" not in res, (q, res.get("error"))
        assert res["knowledge_base_label"] == label
        assert res["retrieval"]["knowledge_base"] == f"mode/{lib}"
        assert res["hits"]
        for hit in res["hits"]:
            assert lib in hit["modes"]
            assert not hit["id"].startswith(forbidden_prefixes), (lib, hit["id"])
        if lib in ("aram", "aram_mayhem"):
            assert res["context"]["kind"] == "mode"
        else:
            assert "position_label" in res["context"] and "metrics" in res["context"]
            assert all(lib in h["modes"] for h in res.get("focus_hits", []))
        assert res["game_mode"]["library"] == lib
        source = res["context"]["source"]
        assert grounded_quantities(res["context"]["text"], {source: res["context"]["text"]}, [source])


def test_classic_aram_never_returns_mayhem_only_notes_even_for_augment_query():
    match = _match(450, game_mode="ARAM")
    tools = review_tools(match, NOTES, None)
    for q in ("海克斯强化符文怎么选？", "海克斯强化和伤害有什么关系", "这局大乱斗怎么打"):
        res = tools.invoke("search_notes", {"query": q})
        for hit in res.get("hits", []):
            assert hit["modes"] == ["aram", "aram_mayhem"] or hit["modes"] == ["aram"]
            assert not hit["id"].startswith("mode/aram_mayhem/")
    ctx = tools.invoke("search_notes", {"query": "大乱斗阵亡交换怎么复盘"})["context"]
    assert "海克斯" not in ctx["text"]
    assert "75 秒" not in ctx["text"]


def test_mayhem_library_shares_only_tagged_aram_basics_and_blocks_classic_only():
    match = _match(2400)
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "海克斯强化没核对怎么复盘伤害和阵亡交换？"})
    assert res["hits"]
    assert any(h["id"].startswith("mode/aram_mayhem/") for h in res["hits"])
    classic_only_ids = {
        r["id"] for r in __import__("json").loads(knowledge_json_path().read_text("utf-8"))
        if r.get("modes") == ["aram"]
    }
    assert all(h["id"] not in classic_only_ids for h in res["hits"])
    assert "海克斯强化选项与触发数据未从客户端时间线读取" in res["context"]["text"]
    assert "海克斯大乱斗知识库复盘框架" in res["game_mode"]["text"]


@pytest.mark.parametrize("queue_id,game_type,game_mode,map_id", [
    (900, "MATCHED_GAME", "URF", 11),
    (1700, "MATCHED_GAME", "CHERRY", 35),
    (0, "CUSTOM_GAME", "PRACTICE_TOOL", 11),
])
def test_special_and_custom_modes_block_cross_library_notes_and_keep_citable_boundary(
    queue_id, game_type, game_mode, map_id
):
    match = _match(queue_id, game_type=game_type, game_mode=game_mode, map_id=map_id)
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "打野路线和插眼视野怎么练？"})

    assert res["code"] == "mode_library_unavailable"
    assert res["hits"] == []
    assert res["retrieval"]["knowledge_base"] is None
    assert (
        res["context"]["kind"] == "mode"
        and res["context"]["source"] in res["context"]["text"]
        or res["context"]["source"]
    )
    assert "不在排位、普通匹配或大乱斗专属知识库范围内" in res["context"]["text"]
    source = res["context"]["source"]
    assert grounded_quantities(res["context"]["text"], {source: res["context"]["text"]}, [source])


def test_unknown_queue_uses_general_non_mode_pool_and_question_can_explicitly_pick_mode():
    unknown_match = _match(None)
    tools = review_tools(unknown_match, NOTES, None)
    general = tools.invoke("search_notes", {"query": "对位经济差怎么计算？"})
    assert general["retrieval"]["knowledge_base"] == "general"
    assert general["retrieval"]["library_policy"] == "unknown_general"
    assert general["hits"] and all(not h["id"].startswith("mode/") for h in general["hits"])

    explicit = tools.invoke("search_notes", {"query": "海克斯大乱斗强化怎么复盘？"})
    assert explicit["retrieval"]["library_policy"] == "question_mode"
    assert explicit["retrieval"]["knowledge_base"] == "mode/aram_mayhem"
    assert all("aram_mayhem" in h["modes"] for h in explicit["hits"])
    assert "只作该模式机制参考" in explicit["game_mode"]["text"]

    no_match_tools = review_tools(None, NOTES, None)
    nomatch = no_match_tools.invoke("search_notes", {"query": "经典大乱斗雪球开团复盘"})
    assert nomatch["retrieval"]["library_policy"] == "question_mode"
    assert nomatch["retrieval"]["knowledge_base"] == "mode/aram"
    assert all("aram" in h["modes"] for h in nomatch["hits"])


def test_collection_filters_ranked_pool_to_reference_layer():
    match = _match(420)
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "补刀多少算正常", "collection": "baselines"})
    assert res["retrieval"]["collection"] == "baselines"
    assert res["hits"]
    assert all(h["id"].startswith(("ref/baseline/", "ref/usage/")) for h in res["hits"])
    assert all("ranked" in h["modes"] for h in res["hits"])


def test_collection_signatures_returns_only_signature_notes():
    match = _match(420)
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "连续阵亡怎么分析", "collection": "signatures"})
    assert res["hits"]
    assert all(h["id"].startswith("ref/signature/") for h in res["hits"])
    assert all("ranked" in h["modes"] for h in res["hits"])


def test_collection_roles_returns_position_notes():
    match = _match(420, player_position="UTILITY")
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "视野怎么复盘", "collection": "roles"})
    assert res["hits"]
    assert all(h["id"].startswith("role/") for h in res["hits"])


def test_collection_never_lends_across_mode_libraries():
    match = _match(450, game_mode="ARAM")
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "补刀多少算正常", "collection": "baselines"})
    # 新规格：子库在当前模式池内为空时回退常规池并在元数据记录，但绝不跨模式借笔记。
    assert res["retrieval"]["collection"] is None
    assert res["retrieval"]["collection_fallback"]["from"] == "baselines"
    for hit in res.get("hits") or []:
        assert "aram" in (hit.get("modes") or [])
        assert not hit["id"].startswith(("mode/ranked/", "mode/normal/"))


def test_methods_collection_falls_back_to_regular_pool_in_general():
    unknown_match = _match(None)
    tools = review_tools(unknown_match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "对位经济差怎么计算？", "collection": "methods"})
    assert res["retrieval"]["collection"] is None
    assert res["hits"]


def test_position_scoped_baselines_reach_matching_position_only():
    bottom = _match(420, player_position="BOTTOM")
    tools = review_tools(bottom, NOTES, None)
    res = tools.invoke("search_notes", {"query": "我的补刀是不是太低了", "collection": "baselines"})
    assert res["hits"]
    assert any(h["id"] == "ref/baseline/bot-cs-strict" for h in res["hits"])
    assert all("BOTTOM" not in (h.get("positions") or []) or h["id"].startswith("ref/baseline/bot")
               for h in res["hits"])
    # 其他位置的专属参照不出现在射手问题的结果里。
    assert all(h["id"] != "ref/baseline/jungle-level" for h in res["hits"])

    top = _match(420, player_position="TOP")
    top_tools = review_tools(top, NOTES, None)
    top_res = top_tools.invoke("search_notes", {"query": "我的补刀是不是太低了", "collection": "baselines"})
    assert top_res["hits"]
    assert all(h["id"] != "ref/baseline/bot-cs-strict" for h in top_res["hits"])


def test_position_scoped_note_hidden_without_position_signal():
    no_position = _match(420, player_position=None)
    tools = review_tools(no_position, NOTES, None)
    res = tools.invoke("search_notes", {"query": "节奏怎么复盘", "collection": "baselines"})
    for hit in res.get("hits", []):
        assert not hit.get("positions"), hit["id"]


def test_question_can_scope_position_without_match():
    no_match_tools = review_tools(None, NOTES, None)
    res = no_match_tools.invoke("search_notes", {"query": "我打野等级是不是落后了", "collection": "baselines"})
    assert res["retrieval"].get("position") == "JUNGLE"
    assert any(h["id"] == "ref/baseline/jungle-level" for h in res["hits"])


def test_baseline_hits_auto_attach_matching_position_reference():
    match = _match(420, player_position="BOTTOM")
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "这局节奏怎么复盘"})
    attached = res.get("baseline_hits") or []
    assert any(h["id"] == "ref/baseline/bot-cs-strict" for h in attached)
    assert all(h["id"].startswith("ref/") and "ranked" in h["modes"] for h in attached)

    utility = review_tools(_match(420, player_position="UTILITY"), NOTES, None)
    utility_res = utility.invoke("search_notes", {"query": "这局节奏怎么复盘"})
    attached_utility = utility_res.get("baseline_hits") or []
    assert attached_utility and all(h["id"] != "ref/baseline/bot-cs-strict" for h in attached_utility)


def test_matchup_hits_auto_attach_by_champion_pair():
    match = _match(420, player_champion_id=122, opponent_champion_id=86, player_position="TOP")
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "这个对位该怎么打"})
    attached = res.get("matchup_hits") or []
    assert attached and attached[0]["id"] == "role/top/matchup-darius-garen"
    assert set(attached[0]["champions"]) == {122, 86}

    # 英雄名进入位置上下文，模型才能说出对位双方。
    context_text = (res.get("context") or {}).get("text", "")
    assert "诺克萨斯之手" in context_text and "德玛西亚之力" in context_text

    # 换一对英雄，附带的笔记随之改变。
    other = review_tools(_match(420, player_champion_id=51, opponent_champion_id=67,
                                player_position="BOTTOM"), NOTES, None)
    other_res = other.invoke("search_notes", {"query": "这个对位该怎么打"})
    other_attached = other_res.get("matchup_hits") or []
    assert other_attached and other_attached[0]["id"] == "role/bottom/matchup-caitlyn-vayne"


def test_matchup_hits_absent_without_champions_or_in_collections():
    no_champions = review_tools(_match(420, player_position="TOP"), NOTES, None)
    assert "matchup_hits" not in no_champions.invoke("search_notes", {"query": "对位怎么打"})

    # 英雄对位是与子库正交的维度：即使模型选了别的子库，对位资料仍然附带。
    scoped = review_tools(_match(420, player_champion_id=122, opponent_champion_id=86,
                                 player_position="TOP"), NOTES, None)
    attached = scoped.invoke("search_notes", {"query": "对位怎么打", "collection": "baselines"})
    ids = [h["id"] for h in attached.get("matchup_hits", [])]
    assert ids[:1] == ["role/top/matchup-darius-garen"]
    assert "matchup/TOP/86-vs-122" in ids
    aram = review_tools(_match(450, game_mode="ARAM"), NOTES, None)
    aram_res = aram.invoke("search_notes", {"query": "这局节奏怎么复盘"})
    assert "baseline_hits" not in aram_res

    explicit = review_tools(_match(420, player_position="BOTTOM"), NOTES, None)
    explicit_res = explicit.invoke("search_notes", {"query": "补刀多少算正常", "collection": "baselines"})
    assert "baseline_hits" not in explicit_res


def test_mechanics_collection_returns_hero_skill_notes():
    match = _match(420, patch="26.24", player_position="TOP",
                   player_champion_id=103, opponent_champion_id=157)
    tools = review_tools(match, NOTES, None)
    res = tools.invoke("search_notes", {"query": "这个英雄的技能冷却和被动怎么算", "collection": "mechanics"})
    assert res["retrieval"]["collection"] == "mechanics"
    assert res["hits"]
    assert all(h["id"].startswith("mechanics/") for h in res["hits"])


def test_kb_tree_only_lists_branches_the_search_can_reach():
    from lol_agent.rag.tree import build_kb_tree

    champions = (103, 157)
    current = {b["key"] for b in build_kb_tree(NOTES, "ranked", "TOP",
                                               champion_ids=champions, patch="26.24")}
    other_patch = {b["key"] for b in build_kb_tree(NOTES, "ranked", "TOP",
                                                   champion_ids=champions, patch="16.22")}
    # 技能机制笔记是 26.24 版本化的：版本不匹配时既不进清单，也确实检索不到，
    # 避免模型选了一个必然返回 knowledge_missing 的分支。
    assert "mechanics" in current
    assert "mechanics" not in other_patch
    general = {"baselines", "signatures", "roles", "methods", "review"}
    assert general <= current and general <= other_patch

    tools = review_tools(_match(420, patch="16.22", player_position="TOP",
                                player_champion_id=103, opponent_champion_id=157), NOTES, None)
    # 子库层在版本不匹配时为空（所以不进 kb_tree），工具层按空 collection 保护回退常规池且不跨库。
    from lol_agent.rag.retrieval import search
    raw_hits = search(NOTES, "技能冷却", "16.22", None, mode_key="ranked",
                      collection="mechanics", champion_ids=champions)
    assert raw_hits == []
    unreachable = tools.invoke("search_notes", {"query": "这个英雄的技能冷却和被动怎么算",
                                                "collection": "mechanics"})
    assert unreachable["retrieval"]["collection"] is None
    assert unreachable["retrieval"]["collection_fallback"]["from"] == "mechanics"
    assert all("ranked" in h["modes"] for h in unreachable.get("hits", []))


def test_next_step_accepts_every_search_collection():
    from lol_agent.domain.review import NextStep
    from lol_agent.rag.retrieval import SEARCH_COLLECTIONS

    for collection in sorted(SEARCH_COLLECTIONS):
        step = NextStep(action="search_notes", collection=collection, query="补查这个缺口")
        assert step.collection == collection
