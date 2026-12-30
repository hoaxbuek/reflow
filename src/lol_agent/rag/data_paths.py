"""运行时大资产路径解析：默认沿用包内 rag/，支持 LOL_RAG_DATA_DIR 指向外部数据目录。"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

PKG_RAG_DIR = Path(__file__).resolve().parent


def rag_data_dir(env: Mapping[str, str] | None = None) -> Path | None:
    source = os.environ if env is None else env
    raw = str(source.get("LOL_RAG_DATA_DIR") or "").strip()
    return Path(raw).expanduser() if raw else None


def missing_asset_hint(asset_name: str, directory: Path) -> str:
    return (
        f"缺少运行时数据文件 {Path(directory) / asset_name}。"
        "恢复方式：python scripts/fetch_rag_data.py --source RELEASE_URL_OR_LOCAL_DIR_OR_ZIP "
        f"--data-dir {Path(directory)} --sha256 {asset_name}=EXPECTED_SHA256；"
        f"或将环境变量 LOL_RAG_DATA_DIR 指向已存放 {asset_name} 的目录。"
    )


def stats_db_path(db_path: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    external = rag_data_dir(env)
    return (external / "stats.sqlite3") if external is not None else PKG_RAG_DIR / "stats.sqlite3"


def knowledge_json_path(data_dir: str | Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    """显式 LOL_RAG_DATA_DIR 优先且不做静默跨目录回退；未设时保持 data_dir/knowledge.json → 包内默认。"""
    external = rag_data_dir(env)
    if external is not None:
        candidate = external / "knowledge.json"
        if not candidate.is_file():
            raise FileNotFoundError(missing_asset_hint("knowledge.json", external))
        return candidate
    if data_dir is not None:
        local = Path(data_dir) / "knowledge.json"
        if local.is_file():
            return local
    bundled = PKG_RAG_DIR / "knowledge.json"
    if not bundled.is_file():
        raise FileNotFoundError(missing_asset_hint("knowledge.json", PKG_RAG_DIR))
    return bundled
