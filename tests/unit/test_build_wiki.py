import json
from pathlib import Path

import pytest

from evals.build_wiki import compile_wiki, main
from lol_agent.rag.guide_ingest import MAX_NOTE_TEXT, load_roster
from lol_agent.rag.retrieval import Note

ROSTER_PATH = Path("src/lol_agent/rag/champion_names.json")
DEFAULT_TEXT = "换血前先确认双方兵线数量与等级差，兵线位置不利时先补刀等回推。"
DEFAULT_EXCERPT = "对线换血之前先确认双方兵线数量与等级差，兵线在对方塔前时再主动换血。"


def _default_collection(rel_path: str) -> str:
    if rel_path.startswith("mode/"):
        return "methods"
    if rel_path.startswith("role/"):
        return "roles"
    if rel_path.startswith("mechanics/"):
        return "mechanics"
    if rel_path.startswith("ref/signature/"):
        return "signatures"
    if rel_path.startswith("ref/"):
        return "baselines"
    return "review"


def _yaml_value(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, list):
        return "[" + ", ".join(_yaml_value(v) for v in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def write_page(wiki_dir: Path, rel_path: str, *, meta: dict | None = None,
               text: str = DEFAULT_TEXT, excerpt: str = DEFAULT_EXCERPT,
               links: str = "", block_lists: bool = False) -> Path:
    base = {
        "id": rel_path[:-3],
        "status": "approved",
        "title": "对线换血与回城方法",
        "collection": _default_collection(rel_path),
        "modes": ["ranked"],
        "positions": ["TOP"],
        "champions": [],
        "patch": "general",
        "keywords": ["兵线", "回城"],
        "source": "单元测试来源",
        "source_url": "https://example.invalid/wiki-test",
        "updated_at": "2026-12-27",
        "source_files": ["wiki/raw/guides/test.md"],
    }
    base.update(meta or {})
    rows = []
    for key, value in base.items():
        if key == "_raw_modes":
            rows.append(f"modes: {value}")
            continue
        if block_lists and isinstance(value, list) and value:
            rows.append(f"{key}:")
            rows.extend(f"  - {_yaml_value(v)}" for v in value)
        else:
            rows.append(f"{key}: {_yaml_value(value)}")
    content = (
        "---\n" + "\n".join(rows) + "\n---\n\n"
        f"## 检索条目\n\n{text}\n\n"
        f"## 原文摘录\n\n> {excerpt}\n\n"
        f"## 机制与关联\n\n{links or '无额外关联。'}\n\n"
        "## 变更记录\n\n- 2026-12-27：测试创建\n"
    )
    path = wiki_dir / "pages" / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, "utf-8", newline="\n")
    return path


# 1. 正常 approved 页面编译通过且字段符合 Note
def test_approved_page_compiles_to_valid_note(tmp_path):
    wiki = tmp_path / "wiki"
    roster = load_roster(ROSTER_PATH)
    chinese_name = roster["122"]["name"]
    write_page(
        wiki, "mode/ranked/guide-alpha.md",
        meta={"champions": [chinese_name, "Garen"], "modes": ["ranked", "normal"]},
        links="关联本页 [[mode/ranked/guide-alpha]]，也可参考机制页。",
        block_lists=True,
    )
    # 机制与关联里出现的数值不进入 Note.text，也不触发数值接地闸门。
    write_page(wiki, "mode/ranked/guide-beta.md", links="备注：内部讨论草稿曾写 9999 金币，不属于检索条目。")

    report = compile_wiki(wiki)
    assert report["rejected"] == []
    assert report["broken_links"] == []
    assert report["summary"]["compiled"] == 2
    assert [n["id"] for n in report["notes"]] == ["mode/ranked/guide-alpha", "mode/ranked/guide-beta"]

    note = Note(**report["notes"][0])
    assert note.id == "mode/ranked/guide-alpha"
    assert note.text == DEFAULT_TEXT
    assert note.modes == ["ranked", "normal"]
    assert note.positions == ["TOP"]
    assert note.champions == [122, 86]
    assert note.keywords == ["兵线", "回城"]
    assert "9999" not in note.text
    assert set(report["notes"][0]) == set(Note.model_fields)

    # CLI dry-run 校验通过且不写输出文件。
    out = tmp_path / "out.json"
    assert main(["--wiki-dir", str(wiki), "--out", str(out), "--dry-run"]) == 0
    assert not out.exists()


def test_build_writes_sorted_idempotent_output_and_index(tmp_path):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-zzz.md")
    write_page(wiki, "mode/ranked/guide-aaa.md")
    write_page(wiki, "review/metrics.md", meta={"collection": "review", "positions": None})

    out = tmp_path / "var" / "notes.json"
    argv = ["--wiki-dir", str(wiki), "--out", str(out), "--update-index"]
    assert main(argv) == 0
    first = out.read_bytes()
    ids = [n["id"] for n in json.loads(out.read_text("utf-8"))]
    assert ids == sorted(ids) == ["mode/ranked/guide-aaa", "mode/ranked/guide-zzz", "review/metrics"]
    assert (wiki / "index.md").exists()

    log_before = (wiki / "log.md").read_text("utf-8")
    assert main(argv) == 0
    assert out.read_bytes() == first
    assert (wiki / "log.md").read_text("utf-8") == log_before  # 无变更时不重复追加日志


# 2. pending_review / rejected 被跳过
@pytest.mark.parametrize("status", ["pending_review", "rejected"])
def test_unapproved_pages_are_skipped(tmp_path, status):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-ok.md")
    # 未审核页面即使正文不合规，也由状态闸门先行跳过。
    write_page(wiki, "mode/ranked/guide-skip.md", meta={"status": status}, text="坏草稿包含未支撑数值 888 金币。")

    report = compile_wiki(wiki)
    assert [n["id"] for n in report["notes"]] == ["mode/ranked/guide-ok"]
    assert report["summary"]["skipped"] == 1
    assert report["skipped"][0]["status"] == status
    assert report["rejected"] == []
    out = tmp_path / "out.json"
    assert main(["--wiki-dir", str(wiki), "--out", str(out), "--dry-run"]) == 0


# 3. id 与路径或 collection 不匹配被拦截
@pytest.mark.parametrize("rel_path, meta, fragment", [
    ("mode/ranked/guide-a.md", {"id": "mode/ranked/guide-other"}, "路径不一致"),
    ("mode/ranked/guide-a.md", {"collection": "roles"}, "前缀"),
    ("mode/ranked/guide-a.md", {"collection": "methods", "modes": ["normal"]}, "目录库"),
    ("mode/ranked/guide-中文名.md", {}, "GUIDE_ID"),
])
def test_id_or_collection_mismatch_blocked(tmp_path, rel_path, meta, fragment):
    wiki = tmp_path / "wiki"
    write_page(wiki, rel_path, meta=meta)
    report = compile_wiki(wiki)
    assert report["notes"] == []
    assert report["summary"]["rejected"] == 1
    joined = "\n".join(report["rejected"][0]["errors"])
    assert fragment in joined

    out = tmp_path / "out.json"
    assert main(["--wiki-dir", str(wiki), "--out", str(out), "--dry-run"]) != 0
    assert not out.exists()


# 4. 检索条目含换行或超过 360 字被拦截
def test_newline_in_entry_blocked(tmp_path):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-a.md", text="第一段换血看兵线。\n第二段回城看塔线。")
    report = compile_wiki(wiki)
    assert report["notes"] == []
    assert any("换行" in e for e in report["rejected"][0]["errors"])


def test_overlong_entry_blocked_and_exact_limit_passes(tmp_path):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-long.md", text="线" * (MAX_NOTE_TEXT + 1))
    report = compile_wiki(wiki)
    assert report["notes"] == []
    assert any(str(MAX_NOTE_TEXT) in e for e in report["rejected"][0]["errors"])

    write_page(wiki, "mode/ranked/guide-exact.md", text="线" * MAX_NOTE_TEXT)
    report2 = compile_wiki(wiki)
    assert "mode/ranked/guide-exact" in [n["id"] for n in report2["notes"]]


# 5. 检索条目出现原文摘录没有的数值被拦截
def test_unsupported_quantity_blocked_with_details(tmp_path, capsys):
    wiki = tmp_path / "wiki"
    text = "若可用金币超过 500 金币仍未回城，先核对兵线是否已经推进到塔下。"
    excerpt = "常见散金观察：身上的未花金币约为 300 金币。"
    write_page(wiki, "mode/ranked/guide-gold.md", text=text, excerpt=excerpt)

    report = compile_wiki(wiki)
    assert report["notes"] == []
    joined = "\n".join(report["rejected"][0]["errors"])
    assert "数值接地" in joined
    assert "500" in joined  # 具体未支撑数值被报告

    assert main(["--wiki-dir", str(wiki), "--dry-run"]) != 0
    assert "500" in capsys.readouterr().out

    # 对照：原文摘录补上同一数值后放行。
    write_page(wiki, "mode/ranked/guide-gold.md", text=text, excerpt=f"{excerpt}参考记录为 500 金币。")
    report_ok = compile_wiki(wiki)
    assert report_ok["rejected"] == []
    assert len(report_ok["notes"]) == 1


# 6. [[断链]] 检测告警与 --strict-links 报错
def test_broken_links_warn_by_default_and_fail_in_strict_mode(tmp_path, capsys):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-alpha.md", links="参考 [[不存在的页面]]")
    write_page(wiki, "mode/ranked/guide-beta.md",
               links="参考 [[mode/ranked/guide-alpha]] 和同目录 [[guide-alpha]]")

    report = compile_wiki(wiki)
    # 默认不阻断构建：两个 approved 页面依然产出。
    assert len(report["notes"]) == 2
    assert report["summary"]["broken_links"] == 1
    assert report["broken_links"][0]["target"] == "不存在的页面"
    assert report["link_warnings"]

    assert main(["--wiki-dir", str(wiki), "--dry-run"]) == 0
    assert "断链" in capsys.readouterr().out

    assert main(["--wiki-dir", str(wiki), "--dry-run", "--strict-links"]) != 0
    assert main(["--wiki-dir", str(wiki), "--out", str(tmp_path / "o.json"), "--strict-links"]) != 0
    assert not (tmp_path / "o.json").exists()


def test_strict_links_passes_when_no_broken_links(tmp_path):
    wiki = tmp_path / "wiki"
    write_page(wiki, "mode/ranked/guide-alpha.md", links="自链 [[mode/ranked/guide-alpha]]")
    out = tmp_path / "out.json"
    assert main(["--wiki-dir", str(wiki), "--out", str(out), "--strict-links"]) == 0
    assert out.exists()
