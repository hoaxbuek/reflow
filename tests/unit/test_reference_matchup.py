from pathlib import Path

from lol_agent.rag.relevance import reference_question
from lol_agent.rag.retrieval import load_review_notes, search


def test_colloquial_dage_and_generic_phrases_are_not_fake_matchups():
    for q in (
        "大家各打各的，普通匹配配合很乱怎么复盘？",
        "打资源的时候队友不来怎么办？",
        "海克斯强化和英雄打法不匹配怎么判断？",
        "打野开局路线被入侵打乱后怎么复盘变奏？",
    ):
        assert reference_question(q) is None, q


def test_genuine_champion_matchup_strips_level_and_question_suffixes():
    ref = reference_question("剑姬打鳄鱼几级好打？")
    assert ref is not None and ref.entities == ("剑姬", "鳄鱼")


def test_non_matchup_queries_keep_pool_intact_for_keyword_and_vector_pool():
    notes = load_review_notes(Path("nonexistent-kb"))
    kw = search(notes, "大家各打各的，普通匹配配合很乱怎么复盘？", "general", None, mode_key="normal")
    assert kw and all("normal" in (n.modes or []) for n in kw)
