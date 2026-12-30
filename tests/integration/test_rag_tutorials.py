import pytest

from lol_agent.rag.retrieval import load_review_notes, search


@pytest.mark.parametrize(("position", "question", "expected"), [
    ("TOP", "冻线要把兵留在塔外吗？", "review/guide/wave-freeze"),
    ("JUNGLE", "对面打野在下路露头，我能反上半区吗？", "role/jungle/guide-trade-camps"),
    ("MIDDLE", "中路没线权要不要跟河道交战？", "role/mid/guide-no-prio"),
    ("BOTTOM", "射手走 A 怎么练？", "role/bottom/guide-orbwalk"),
    ("UTILITY", "辅助放深眼需要什么条件？", "role/utility/guide-deep-ward"),
    ("TOP", "兵线卡在自己塔前怎么留？", "review/guide/wave-freeze"),
    ("JUNGLE", "对面打野抓下了我能偷野吗？", "role/jungle/guide-trade-camps"),
    ("BOTTOM", "选了射手，想学边走边 A。", "role/bottom/guide-orbwalk"),
    ("BOTTOM", "远程兵挨塔打之前要先垫刀吗？", "role/bottom/scene-tower-prehit"),
    ("BOTTOM", "我在自家塔下收线，远程兵还没挨塔打该压点血吗？", "role/bottom/scene-tower-prehit"),
    ("MIDDLE", "河道开打我还在塔下，怎么支援？", "role/mid/scene-late-follow"),
    ("MIDDLE", "河蟹旁边人家打起来，我中线刚被推到塔里，队友等不及怎么办？", "role/mid/scene-late-follow"),
    ("JUNGLE", "放龙换塔结算，从什么时候开始记？", "review/scene/trade-clock"),
])
def test_tutorial_queries_return_published_sources(tmp_path, position, question, expected):
    hits = search(load_review_notes(tmp_path), question, "26.23", None, position=position)
    assert hits
    assert hits[0].id == expected
    assert hits[0].source.startswith("https://")


def test_versioned_tutorial_only_applies_to_its_patch(tmp_path):
    notes = load_review_notes(tmp_path)
    question = "剑姬打鳄鱼一级怎么换血？"
    # 该笔记带 champions 标签：检索需提供匹配的英雄上下文（工具层由本局双方英雄自动传入）。
    hits = search(notes, question, "25.21", None, position="TOP", champion_ids={114, 58})
    assert [hit.id for hit in hits] == ["role/top/guide-fiora-renekton"]
    assert search(notes, question, "26.23", None, position="TOP", champion_ids={114, 58}) == []
    # 无英雄上下文时，带英雄标签的笔记不进入池（对位笔记只在对位匹配时可见）。
    assert search(notes, question, "25.21", None, position="TOP") == []


def test_exact_document_id_remains_scoped_to_patch_and_position(tmp_path):
    notes = load_review_notes(tmp_path)
    ident = "role/top/guide-fiora-renekton"
    assert [hit.id for hit in search(notes, ident, "25.21", None, position="TOP",
                                     champion_ids={114, 58})] == [ident]
    assert search(notes, ident, "26.23", None, position="TOP", champion_ids={114, 58}) == []
    assert search(notes, ident, "25.21", None, position="BOTTOM", champion_ids={114, 58}) == []
    assert search(notes, ident, "25.21", None, position="TOP") == []


@pytest.mark.parametrize(("document", "question", "section", "heading"), [
    ("wave-recall", "回城到回线之间的实际漏刀怎么数？", 3, "第三波回线后算实际漏了几刀"),
    ("objective-review", "打龙过程中发现敌方靠近，怎么复盘转身接战？", 2, "决定打资源前先说清遇敌怎么转身"),
])
def test_long_articles_return_the_matching_section_with_its_source(tmp_path, document, question, section, heading):
    notes = load_review_notes(tmp_path)
    prefix = f"review/long/{document}/"
    chunks = [note for note in notes if note.id.startswith(prefix)]
    assert [note.id for note in chunks] == [f"{prefix}{ordinal}-0" for ordinal in range(5)]
    assert sum(len(note.text) for note in chunks) > 800
    assert all(note.patch == "general" and note.source == chunks[0].source for note in chunks)

    hit = search(notes, question, "26.23", None)[0]
    assert hit.id == f"{prefix}{section}-0"
    assert hit.text.splitlines()[0] == heading
    assert hit.source.startswith("https://")
