from pathlib import Path

from lol_agent.domain.review import Match
from lol_agent.rag.retrieval import Note, load_review_notes, matches_position
from lol_agent.rag.tree import build_kb_tree
from lol_agent.tools.registry import review_tools


def test_four_part_game_version_reaches_versioned_notes_and_mechanics():
    notes = load_review_notes(Path("nonexistent-kb-dir"))
    match = Match(
        match_id="VER-4SEG", server="HN1", patch="26.24.123.4567", queue_id=420,
        player_position="MIDDLE", player_champion_id=103, opponent_champion_id=157,
        frames=[{"minute": 10, "player_gold": 5000, "opponent_gold": 5100}],
    )
    tools = review_tools(match, notes, None)

    mech = tools.invoke("search_notes", {"query": "技能机制 冷却", "collection": "mechanics"})
    assert mech.get("code") != "knowledge_missing"
    assert mech["hits"]
    assert all(h["patch"] == "26.24" for h in mech["hits"])

    # 直接查版本化知识（池内版本线归一后 26.24 笔记可达）
    from lol_agent.rag.retrieval import search
    hits = search(notes, "补刀 经济 复盘", "26.24.123.4567", None, k=5, mode_key="ranked")
    assert hits and {h.patch for h in hits} <= {"general", "26.24"}

    # 用已知 26.24 笔记的标题作查询，验证 4 段版本号归一后能命中该版本笔记
    title_query = mech["hits"][0]["title"]
    versioned_hits = search(notes, title_query, "26.24.123.4567", None, k=3, mode_key="ranked",
                            champion_ids=(103, 157))
    assert "26.24" in {h.patch for h in versioned_hits}

    # kb_tree 的 patch 口径与 search 一致：4 段版本号下 mechanics 分支可见
    tree = build_kb_tree(notes, "ranked", "TOP", champion_ids=(103, 157), patch="26.24.123.4567")
    assert "mechanics" in {branch["key"] for branch in tree}


def test_empty_positions_list_overrides_role_prefix_implicit_position():
    explicit_all = Note(id="role/jungle/general-mechanic", patch="general", title="通用打野机制",
                        source="t", text="正文", positions=[])
    implicit_jungle = Note(id="role/jungle/general-mechanic", patch="general", title="通用打野机制",
                           source="t", text="正文", positions=None)
    assert matches_position(explicit_all, "TOP") is True
    assert matches_position(explicit_all, "JUNGLE") is True
    assert matches_position(implicit_jungle, "TOP") is False
    assert matches_position(implicit_jungle, "JUNGLE") is True
