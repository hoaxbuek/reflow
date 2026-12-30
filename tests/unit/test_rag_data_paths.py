import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

from lol_agent.rag import data_paths
from lol_agent.rag.data_paths import knowledge_json_path, stats_db_path
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.rag.stats_store import OpggStore, ensure_schema
from lol_agent.tools import registry as reg

ROOT = Path(__file__).resolve().parents[2]


def _load_fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_rag_data", ROOT / "scripts" / "fetch_rag_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch_mod = _load_fetch_module()


def _note_payload(note_id="review/ext-test"):
    return [{
        "id": note_id, "patch": "general", "title": "外部数据目录测试笔记",
        "source": "unit-test", "text": "这是外部 LOL_RAG_DATA_DIR 提供的测试正文。", "keywords": ["外部目录"],
    }]


def _write_sources(src_dir: Path) -> dict[str, str]:
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "knowledge.json").write_bytes(json.dumps(_note_payload()).encode("utf-8"))
    (src_dir / "stats.sqlite3").write_bytes(b"fake-sqlite-payload-for-hash-test")
    return {name: hashlib.sha256((src_dir / name).read_bytes()).hexdigest() for name in fetch_mod.ASSET_NAMES}


def test_default_paths_and_lazy_env_resolution_for_stores(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled-rag"
    bundled.mkdir()
    monkeypatch.setattr(data_paths, "PKG_RAG_DIR", bundled)
    monkeypatch.delenv("LOL_RAG_DATA_DIR", raising=False)
    assert stats_db_path() == bundled / "stats.sqlite3"

    # 未设环境变量且包内无副本（④ 后未配置状态）：查询明确给出恢复命令。
    with pytest.raises(FileNotFoundError, match="fetch_rag_data.py"):
        OpggStore().available_lines()

    # 包内有最小合法 SQLite 时回退路径可直接只读查询。
    ensure_schema(bundled / "stats.sqlite3")
    assert OpggStore().available_lines() == []

    # 模块级单例在 import 后设置环境变量也应即时生效（覆盖 .env 后加载场景）。
    monkeypatch.setenv("LOL_RAG_DATA_DIR", str(tmp_path))
    expected_db = tmp_path / "stats.sqlite3"
    assert OpggStore().db_path == str(expected_db)
    assert reg.OPGG_STORE.db_path == str(expected_db)


def test_active_runtime_knowledge_and_stats_readable():
    assert len(load_review_notes(None)) > 1000
    assert OpggStore().available_lines()


def test_missing_assets_raise_clear_recovery_instructions(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_RAG_DATA_DIR", str(tmp_path / "missing-dir"))
    with pytest.raises(FileNotFoundError) as db_exc:
        OpggStore().available_lines()
    assert "scripts/fetch_rag_data.py" in str(db_exc.value)
    assert "LOL_RAG_DATA_DIR" in str(db_exc.value)

    with pytest.raises(FileNotFoundError) as kb_exc:
        load_review_notes(tmp_path / "also-missing")
    assert "scripts/fetch_rag_data.py" in str(kb_exc.value)
    assert str(tmp_path / "missing-dir" / "knowledge.json") in str(kb_exc.value)


def test_knowledge_path_precedence_and_explicit_env_no_silent_fallback(tmp_path, monkeypatch):
    external = tmp_path / "external"
    external.mkdir()
    (external / "knowledge.json").write_text(json.dumps(_note_payload("review/ext-only")), encoding="utf-8")
    monkeypatch.setenv("LOL_RAG_DATA_DIR", str(external))
    notes = load_review_notes(tmp_path / "local-var")
    assert {n.id for n in notes} == {"review/ext-only"}
    assert knowledge_json_path() == external / "knowledge.json"

    local_var = tmp_path / "var"
    local_var.mkdir()
    (local_var / "knowledge.json").write_text(json.dumps(_note_payload("review/local-var")), encoding="utf-8")
    monkeypatch.delenv("LOL_RAG_DATA_DIR", raising=False)
    assert {n.id for n in load_review_notes(local_var)} == {"review/local-var"}

    # 无 data_dir 覆盖时回退包内目录（用独立临时目录模拟，兼容 ④ 前后两种物理布局）。
    bundled = tmp_path / "pkg-rag"
    bundled.mkdir()
    (bundled / "knowledge.json").write_text(
        json.dumps(_note_payload("review/bundled-fallback")), encoding="utf-8"
    )
    monkeypatch.setattr(data_paths, "PKG_RAG_DIR", bundled)
    assert {n.id for n in load_review_notes(Path("nonexistent-kb-dir"))} == {"review/bundled-fallback"}

    # 包内回退也不存在时显式报错并给恢复命令，不静默读其他目录。
    (bundled / "knowledge.json").unlink()
    with pytest.raises(FileNotFoundError, match="scripts/fetch_rag_data.py"):
        load_review_notes(Path("nonexistent-kb-dir"))


def test_fetch_from_dir_is_atomic_verified_and_protects_existing_files(tmp_path):
    src = tmp_path / "src"
    expected = _write_sources(src)
    dest = tmp_path / "dest"

    results = fetch_mod.fetch_assets(str(src), dest, list(fetch_mod.ASSET_NAMES), expected)
    assert set(results.values()) == {"fetched"}
    assert fetch_mod.hash_file(dest / "knowledge.json") == expected["knowledge.json"]

    again = fetch_mod.fetch_assets(str(src), dest, list(fetch_mod.ASSET_NAMES), expected)
    assert set(again.values()) == {"skipped-existing"}

    original = (dest / "knowledge.json").read_bytes()
    new_bytes = b'[{"changed": true}]'
    (src / "knowledge.json").write_bytes(new_bytes)
    new_expected = dict(expected, **{"knowledge.json": hashlib.sha256(new_bytes).hexdigest()})
    with pytest.raises(FileExistsError, match="--force"):
        fetch_mod.fetch_assets(str(src), dest, ["knowledge.json"], new_expected)
    assert (dest / "knowledge.json").read_bytes() == original

    # force 覆盖也必须先过 SHA-256：错误哈希时连原文件都保持不变，且无临时文件残留。
    wrong_expected = dict(expected, **{"knowledge.json": "0" * 64})
    with pytest.raises(ValueError, match="SHA-256 校验失败"):
        fetch_mod.fetch_assets(str(src), dest, ["knowledge.json"], wrong_expected, force=True)
    assert (dest / "knowledge.json").read_bytes() == original
    assert not [p for p in dest.iterdir() if p.suffix == ".tmp"]

    forced = fetch_mod.fetch_assets(str(src), dest, ["knowledge.json"], new_expected, force=True)
    assert forced["knowledge.json"] == "fetched"
    assert (dest / "knowledge.json").read_bytes() == new_bytes


def test_fetch_from_zip_rejects_traversal_and_non_root_entries(tmp_path):
    archive = tmp_path / "assets.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("knowledge.json", b'[{"root": 1}]')
        zf.writestr("sub/stats.sqlite3", b"nested-not-allowed")
        zf.writestr("../evil.json", b"evil")
    dest = tmp_path / "dest"
    expected = {
        "knowledge.json": hashlib.sha256(b'[{"root": 1}]').hexdigest(),
        "stats.sqlite3": hashlib.sha256(b"nested-not-allowed").hexdigest(),
    }
    results = fetch_mod.fetch_assets(str(archive), dest, ["knowledge.json"], expected)
    assert results["knowledge.json"] == "fetched"
    assert not (tmp_path / "evil.json").exists()
    assert not (dest / "sub").exists()
    with pytest.raises(FileNotFoundError, match="根目录缺少"):
        fetch_mod.fetch_assets(str(archive), tmp_path / "dest2", ["stats.sqlite3"], expected)


def test_fetch_from_file_url_and_cli_manifest_verify_only(tmp_path, capsys):
    src = tmp_path / "src"
    expected = _write_sources(src)
    dest = tmp_path / "url-dest"
    url = src.resolve().as_uri()
    results = fetch_mod.fetch_assets(url, dest, list(fetch_mod.ASSET_NAMES), expected)
    assert set(results.values()) == {"fetched"}

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(expected), encoding="utf-8")
    cli_dest = tmp_path / "cli-dest"
    code = fetch_mod.main([
        "--source", url, "--data-dir", str(cli_dest), "--manifest", str(manifest),
    ])
    assert code == 0 and json.loads(capsys.readouterr().out)["results"]["stats.sqlite3"] == "fetched"

    assert fetch_mod.main(["--data-dir", str(cli_dest), "--manifest", str(manifest), "--verify-only"]) == 0
    capsys.readouterr()

    assert fetch_mod.main(["--source", url, "--data-dir", str(tmp_path / "no-hash"), "--files", "knowledge.json"]) == 1
    assert "SHA-256" in capsys.readouterr().err

    (cli_dest / "knowledge.json").write_bytes(b"tampered")
    assert fetch_mod.main(["--data-dir", str(cli_dest), "--manifest", str(manifest), "--verify-only"]) == 1
    capsys.readouterr()
    assert (cli_dest / "knowledge.json").read_bytes() == b"tampered"


def test_committed_manifest_is_well_formed_and_matches_synced_data():
    manifest_path = ROOT / "scripts" / "rag_data_manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8"))
    assert set(manifest) == {"knowledge.json", "stats.sqlite3"}
    for digest in manifest.values():
        assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    synced_dir = ROOT / "var" / "rag-data"
    if synced_dir.is_dir():
        for name, digest in manifest.items():
            target = synced_dir / name
            if target.is_file():
                assert hashlib.sha256(target.read_bytes()).hexdigest() == digest


def test_build_patch_data_no_longer_resurrects_patch_json(tmp_path):
    from evals import build_patch_data

    # 用自包含小 CSV（不依赖根目录不入库的抓取 CSV），同时覆盖 MID/SUPPORT 分路归一。
    roster = tmp_path / "roster.csv"
    roles = tmp_path / "roles.csv"
    longs = tmp_path / "long.csv"
    roster.write_text("champion_en\nAhri\nYasuo\n", encoding="utf-8")
    roles.write_text(
        "patch_official,champion_en,role,tier_filter\n"
        "26.24,Ahri,MID,emerald\n26.24,Yasuo,SUPPORT,emerald\n",
        encoding="utf-8",
    )
    longs.write_text(
        "champion_en,opponent_en,role,win_rate_pct,games\nAhri,Yasuo,MID,52.1,100\n",
        encoding="utf-8",
    )
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    payload = build_patch_data.build(roster, roles, longs)

    assert payload["patch_line"] == "26.24" and "ahri|MIDDLE|yasuo" in payload["matchups"]
    assert payload["roles"]["ahri"] == ["MIDDLE"] and payload["roles"]["yasuo"] == ["UTILITY"]
    assert not hasattr(build_patch_data, "OUT_DIR")
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before  # build() 零文件写入副作用
