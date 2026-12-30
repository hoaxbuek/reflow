"""人工审核工具：清单、详情、通过/驳回、Markdown 审核单、交互式审核。"""
import json

from evals import review_guides


def _write_drafts(tmp_path):
    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir()
    payload = {
        "version": 1,
        "source_file": "guide.md",
        "drafts": [
            {"id": "mode/ranked/guide-a-s1", "status": "pending_review", "title": "换血",
             "text": "换血前先确认兵线。", "keywords": ["换血"], "modes": ["ranked"],
             "positions": ["TOP"], "champions": [122], "source": "示例",
             "source_excerpt": "换血前先确认兵线，否则先补刀。"},
            {"id": "mode/ranked/guide-a-s2", "status": "approved", "title": "回城",
             "text": "回城前推线。", "keywords": ["回城"], "modes": ["ranked"],
             "positions": None, "champions": [], "source": "示例",
             "source_excerpt": "回城前推线。"},
        ],
    }
    (drafts_dir / "a.draft.json").write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
    payload2 = {
        "version": 1, "source_file": "b.md",
        "drafts": [{"id": "mode/ranked/guide-b-s1", "status": "pending_review", "title": "视野",
                    "text": "先看视野。", "keywords": ["视野"], "modes": ["ranked"],
                    "positions": None, "champions": [], "source": "示例",
                    "source_excerpt": "先看视野。"}],
    }
    (drafts_dir / "b.draft.json").write_text(json.dumps(payload2, ensure_ascii=False), "utf-8")
    return drafts_dir


def test_pending_lists_only_pending_drafts(tmp_path):
    drafts_dir = _write_drafts(tmp_path)
    rows = review_guides.pending(drafts_dir)
    assert [d["id"] for _, _, d in rows] == ["mode/ranked/guide-a-s1", "mode/ranked/guide-b-s1"]


def test_update_status_approves_and_rejects_and_reports_missing(tmp_path):
    drafts_dir = _write_drafts(tmp_path)
    updated, missing = review_guides.update_status(
        drafts_dir, ["mode/ranked/guide-a-s1", "nope"], "approved", "核对无误")
    assert updated == ["mode/ranked/guide-a-s1"] and missing == ["nope"]
    payload = json.loads((drafts_dir / "a.draft.json").read_text("utf-8"))
    assert payload["drafts"][0]["status"] == "approved"
    assert payload["drafts"][0]["review_notes"] == "核对无误"
    assert payload["drafts"][1]["status"] == "approved"  # 其它草稿不动

    updated, missing = review_guides.update_status(drafts_dir, ["mode/ranked/guide-b-s1"], "rejected")
    assert updated == ["mode/ranked/guide-b-s1"] and missing == []
    payload2 = json.loads((drafts_dir / "b.draft.json").read_text("utf-8"))
    assert payload2["drafts"][0]["status"] == "rejected"


def test_export_markdown_shows_text_and_source_excerpt(tmp_path):
    drafts_dir = _write_drafts(tmp_path)
    out = tmp_path / "sheet.md"
    count = review_guides.export_markdown(drafts_dir, out)
    assert count == 2
    sheet = out.read_text("utf-8")
    assert "换血" in sheet and "原文对照" in sheet and "换血前先确认兵线，否则先补刀。" in sheet
    assert "mode/ranked/guide-a-s2" not in sheet  # 已 approved 的不进审核单


def test_show_resolves_partial_id_and_rejects_ambiguity(tmp_path):
    drafts_dir = _write_drafts(tmp_path)
    rows = review_guides.load_drafts(drafts_dir)
    path, draft = review_guides._resolve(rows, "guide-b-s1")
    assert draft["id"] == "mode/ranked/guide-b-s1" and path.name == "b.draft.json"
    try:
        review_guides._resolve(rows, "guide-")
    except KeyError as exc:
        assert "多条" in str(exc)
    else:
        raise AssertionError("ambiguous query should raise")


def test_interactive_approves_and_rejects(tmp_path, monkeypatch, capsys):
    drafts_dir = _write_drafts(tmp_path)
    answers = iter(["a", "内容核对无误", "r", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert review_guides.interactive(drafts_dir) == 0
    payload = json.loads((drafts_dir / "a.draft.json").read_text("utf-8"))
    assert payload["drafts"][0]["status"] == "approved"
    payload2 = json.loads((drafts_dir / "b.draft.json").read_text("utf-8"))
    assert payload2["drafts"][0]["status"] == "rejected"
    assert "审核结束" in capsys.readouterr().out


def test_cli_approve_flag_exit_code(tmp_path, capsys):
    drafts_dir = _write_drafts(tmp_path)
    code = review_guides.main(["--drafts", str(drafts_dir), "--approve", "mode/ranked/guide-a-s1"])
    assert code == 0
    assert "下一步" in capsys.readouterr().out
    code = review_guides.main(["--drafts", str(drafts_dir), "--reject", "does-not-exist"])
    assert code == 1
