"""教学内容摄取管线：清洗 / 切节 / 蒸馏 / 校验 / 草稿审核 / 合并入库。"""
import json
from pathlib import Path

import pytest

from evals import build_guide_layer, ingest_guides
from lol_agent.rag.guide_ingest import (
    MAX_NOTE_TEXT,
    clean_guide,
    distill_sections,
    parse_front_matter,
    parse_sections,
    split_text,
    validate_draft,
)

ROSTER_PATH = Path("src/lol_agent/rag/champion_names.json")
ROSTER = json.loads(ROSTER_PATH.read_text("utf-8"))["champions"]

SAMPLE = """---
title: 上单换血与回城
source: 示例攻略
source_url: https://example.invalid/g
mode: ranked
positions: TOP
champions: 122, 86
slug: sample-top
---
## 换血前看兵线

对线换血前先确认双方兵线数量与等级差；兵线在对方塔前时再主动换血，否则先补刀等兵线回推。

## 回城时机

回城前先把兵线推到对方塔下，避免漏掉一整波兵。回城后对比前后一分钟的补刀与等级。
"""


def test_clean_guide_html_keeps_headings_and_drops_scripts():
    raw = "<html><body><script>evil()</script><h1>标题</h1><h2>换血前看兵线</h2><p>先确认兵线。</p></body></html>"
    cleaned = clean_guide(raw, ".html")
    assert "evil" not in cleaned
    assert "## 换血前看兵线" in cleaned
    assert "先确认兵线。" in cleaned


def test_front_matter_and_sections_split_on_second_level_headings():
    meta, body = parse_front_matter(clean_guide(SAMPLE))
    assert meta["mode"] == "ranked"
    assert meta["positions"] == "TOP"
    sections = parse_sections(body)
    assert [h for h, _ in sections] == ["换血前看兵线", "回城时机"]
    assert "双方兵线数量" in sections[0][1]


def test_intro_before_first_section_is_preserved():
    body = "导语：先看本局数据再下结论。\n\n## 第一节\n正文一。\n\n## 第二节\n正文二。\n"
    sections = parse_sections(body)
    assert [h for h, _ in sections] == ["", "第一节", "第二节"]
    assert "导语" in sections[0][1]
    drafts = distill_sections({"mode": "ranked", "title": "文档标题"}, sections, "intro-doc")
    assert len(drafts) == 3
    assert drafts[0]["title"] == "文档标题"


def test_bom_and_chinese_filenames_do_not_collide(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    body = "---\nmode: ranked\nchampions: 122\n---\n\n## 换血\n先换血再补刀。\n"
    for name in ("诺手攻略.md", "盖伦攻略.md"):
        (src / name).write_text("\ufeff" + body, "utf-8")
    results = [
        ingest_guides.ingest_file(p, tmp_path / "out", roster=ROSTER, source_root=src)
        for p in sorted(src.glob("*.md"))
    ]
    assert all(r["drafts"] == 1 and not r["errors"] for r in results)
    files = sorted(p.name for p in (tmp_path / "out").glob("*.draft.json"))
    assert len(files) == 2 and len(set(files)) == 2
    ids = [
        json.loads((tmp_path / "out" / f).read_text("utf-8"))["drafts"][0]["id"]
        for f in files
    ]
    assert len(set(ids)) == 2


def test_llm_empty_text_skips_section_without_fallback(monkeypatch, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "guide.md").write_text(SAMPLE, "utf-8")
    calls = []

    def fake_distill(model, heading, content):
        calls.append(heading)
        if heading == "换血前看兵线":
            return ingest_guides.DistilledNote(title="", text="", keywords=[])
        return ingest_guides.DistilledNote(
            title="回城时机", text="回城前先推线再回城，回城后看补刀与等级。",
            keywords=["回城时机"])

    monkeypatch.setattr(ingest_guides, "_llm_distill", fake_distill)
    result = ingest_guides.ingest_file(src / "guide.md", tmp_path / "out", roster=ROSTER,
                                       model="fake-model", source_root=src)
    assert result["drafts"] == 1 and not result["errors"]
    assert calls == ["换血前看兵线", "回城时机"]
    payload = json.loads((tmp_path / "out" / "sample-top.draft.json").read_text("utf-8"))
    assert [d["title"] for d in payload["drafts"]] == ["回城时机"]


def test_split_text_stays_under_limit_and_keeps_every_sentence():
    text = "。".join(f"第{i}句在复盘时要核对兵线与等级变化" for i in range(1, 40)) + "。"
    chunks = split_text(text, MAX_NOTE_TEXT)
    assert all(len(c) <= MAX_NOTE_TEXT for c in chunks)
    assert "".join(chunks) == text.replace(" ", "")


def test_distill_sections_is_deterministic_and_produces_valid_pending_drafts():
    meta, body = parse_front_matter(clean_guide(SAMPLE))
    drafts = distill_sections(meta, parse_sections(body), "sample-top",
                              roster=ROSTER, source_file="sample-top.md")
    again = distill_sections(meta, parse_sections(body), "sample-top",
                             roster=ROSTER, source_file="sample-top.md")
    assert drafts == again
    assert len(drafts) == 2
    for draft in drafts:
        assert draft["status"] == "pending_review"
        assert draft["id"].startswith("mode/ranked/guide-sample-top-")
        assert draft["modes"] == ["ranked"]
        assert draft["positions"] == ["TOP"]
        assert draft["champions"] == [122, 86]
        assert validate_draft(draft, roster=ROSTER) == []


def test_validate_rejects_fabricated_number_and_bad_metadata():
    good = {
        "id": "mode/ranked/guide-x-kill", "status": "pending_review", "title": "击杀核对",
        "text": "胜率 55%，样本 100 场。", "keywords": ["击杀核对"],
        "modes": ["ranked"], "positions": None, "champions": [],
        "source_excerpt": "胜率 55%，样本 100 场。",
    }
    assert validate_draft(good, roster=ROSTER) == []

    fabricated = dict(good, text="胜率 60%，样本 100 场。")
    assert any("数值未在原文出现" in e for e in validate_draft(fabricated, roster=ROSTER))

    bad_meta = dict(good, modes=["arena"], positions=["SUPPORT"], champions=[999999],
                    id="not-a-guide-id", status="unknown")
    errors = validate_draft(bad_meta, roster=ROSTER)
    assert any("id 不合规" in e for e in errors)
    assert any("status 不合规" in e for e in errors)
    assert any("modes" in e for e in errors)
    assert any("positions" in e for e in errors)
    assert any("champions" in e for e in errors)


def test_ingest_preserves_review_status_when_content_unchanged(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "guide.md").write_text(SAMPLE, "utf-8")
    draft_path = tmp_path / "out" / "sample-top.draft.json"
    first = ingest_guides.ingest_file(src / "guide.md", draft_path.parent, roster=ROSTER, source_root=src)
    assert first["drafts"] == 2 and not first["errors"]
    payload = json.loads(draft_path.read_text("utf-8"))
    payload["drafts"][0]["status"] = "approved"
    draft_path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")

    ingest_guides.ingest_file(src / "guide.md", draft_path.parent, roster=ROSTER, source_root=src)
    again = json.loads(draft_path.read_text("utf-8"))
    assert again["drafts"][0]["status"] == "approved"
    assert again["drafts"][1]["status"] == "pending_review"

    (src / "guide.md").write_text(SAMPLE.replace("先补刀等兵线回推", "先补刀等兵线回推再说"), "utf-8")
    ingest_guides.ingest_file(src / "guide.md", draft_path.parent, roster=ROSTER, source_root=src)
    changed = json.loads(draft_path.read_text("utf-8"))
    assert changed["drafts"][0]["status"] == "pending_review"


def test_ingest_rejects_undeclared_and_unknown_champion(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "bad.md").write_text(SAMPLE.replace("champions: 122, 86", "champions: NotAChampion"), "utf-8")
    result = ingest_guides.ingest_file(src / "bad.md", tmp_path / "out", roster=ROSTER, source_root=src)
    assert result["drafts"] == 0
    assert any("未知英雄" in e for e in result["errors"])


def test_build_merges_only_approved_drafts_and_is_idempotent(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "guide.md").write_text(SAMPLE, "utf-8")
    drafts_dir = tmp_path / "drafts"
    ingest_guides.ingest_file(source / "guide.md", drafts_dir, roster=ROSTER, source_root=source)
    draft_path = drafts_dir / "sample-top.draft.json"
    payload = json.loads(draft_path.read_text("utf-8"))
    payload["drafts"][0]["status"] = "approved"
    draft_path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")

    knowledge = tmp_path / "knowledge.json"
    knowledge.write_text(json.dumps([{
        "id": "mode/ranked/lane-state-recall", "patch": "general", "title": "旧笔记",
        "source": "x", "text": "旧笔记正文", "keywords": ["旧"], "champions": [],
        "modes": ["ranked"],
    }], ensure_ascii=False), "utf-8")

    first = build_guide_layer.build(knowledge, drafts_dir, ROSTER_PATH)
    assert first["approved"] == 1 and first["total"] == 2
    second = build_guide_layer.build(knowledge, drafts_dir, ROSTER_PATH)
    assert second == first
    notes = json.loads(knowledge.read_text("utf-8"))
    ids = [n["id"] for n in notes]
    assert ids[0] == "mode/ranked/lane-state-recall"
    assert ids[1] == payload["drafts"][0]["id"]
    assert notes[1]["modes"] == ["ranked"] and notes[1]["positions"] == ["TOP"]
    assert notes[1]["champions"] == [122, 86]
    assert notes[1]["title"] == "换血前看兵线"

    # 撤回审核：重跑后 guide 笔记消失，其余笔记不动。
    payload["drafts"][0]["status"] = "rejected"
    draft_path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
    third = build_guide_layer.build(knowledge, drafts_dir, ROSTER_PATH)
    assert third["approved"] == 0 and third["total"] == 1
    assert [n["id"] for n in json.loads(knowledge.read_text("utf-8"))] == ["mode/ranked/lane-state-recall"]


def test_build_refuses_invalid_approved_draft_without_writing(tmp_path):
    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir()
    bad = {
        "id": "mode/ranked/guide-bad-fabricated", "status": "approved", "title": "编造数值",
        "text": "胜率 99%。", "keywords": ["胜率"], "modes": ["ranked"], "positions": None,
        "champions": [], "source_excerpt": "胜率 55%，样本 100 场。",
    }
    (drafts_dir / "bad.draft.json").write_text(json.dumps({"drafts": [bad]}, ensure_ascii=False), "utf-8")
    knowledge = tmp_path / "knowledge.json"
    knowledge.write_text("[]", "utf-8")
    with pytest.raises(ValueError, match="数值未在原文出现"):
        build_guide_layer.build(knowledge, drafts_dir, ROSTER_PATH)
    assert knowledge.read_text("utf-8") == "[]"
