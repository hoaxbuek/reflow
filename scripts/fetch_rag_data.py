#!/usr/bin/env python3
"""拉取/解包 Reflow 运行时数据资产（knowledge.json、stats.sqlite3），做 SHA-256 校验后原子落盘。

来源 --source 支持：
- 本地目录（目录内需有对应文件名的文件）；
- 本地 .zip 归档（文件须位于归档根目录，文件名精确为 knowledge.json / stats.sqlite3）；
- HTTP(S) 或 file:// URL（Release 资产目录前缀，如 .../releases/download/v1.0.0，或直接以文件名结尾的单文件 URL）。

安全约束：
- 必须为每个目标文件提供预期 SHA-256（--sha256 文件名=HEX 可重复，或 --manifest manifest.json）；
- 先写同目录临时文件并流式计算 SHA-256，校验一致才 os.replace 原子替换；失败不改动已有文件；
- 目标已存在且未加 --force 时：哈希一致幂等跳过，哈希不同报错拒绝覆盖。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

ASSET_NAMES = ("knowledge.json", "stats.sqlite3")
PKG_RAG_DIR = Path(__file__).resolve().parents[1] / "src" / "lol_agent" / "rag"
CHUNK_BYTES = 1024 * 1024


def _sha256_hex(value: str) -> str:
    digest = value.strip().lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError(f"非法的 SHA-256（须为 64 位十六进制）：{value!r}")
    return digest


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _expected_hashes(args) -> dict[str, str]:
    expected = {}
    if args.manifest:
        raw = json.loads(Path(args.manifest).read_text("utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("sha256"), dict):
            raw = raw["sha256"]
        if not isinstance(raw, dict):
            raise ValueError("--manifest 必须是 {文件名: sha256} JSON 对象")
        for key, value in raw.items():
            if key in ASSET_NAMES and isinstance(value, str):
                expected[key] = _sha256_hex(value)
    for item in args.sha256 or []:
        name, sep, digest = item.partition("=")
        if not sep or name.strip() not in ASSET_NAMES:
            raise ValueError(f"--sha256 格式应为 文件名=64位十六进制，当前为 {item!r}")
        expected[name.strip()] = _sha256_hex(digest)
    missing = [name for name in args.files if name not in expected]
    if missing:
        raise ValueError(f"缺少预期 SHA-256（请用 --sha256 或 --manifest 提供）：{', '.join(missing)}")
    return expected


def _url_for(source: str, name: str) -> str:
    path = urllib.parse.urlparse(source).path
    if path.endswith("/" + name):
        return source
    return source.rstrip("/") + "/" + name


@contextmanager
def _open_source_stream(source: str, name: str, timeout: float):
    scheme = urllib.parse.urlparse(source).scheme.lower()
    if scheme in ("http", "https", "file"):
        url = _url_for(source, name)
        response = None
        try:
            response = urllib.request.urlopen(url, timeout=timeout)
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"无法从 {url} 下载 {name}：{exc}") from exc
        try:
            yield response
        finally:
            response.close()
        return

    local = Path(source)
    if local.is_dir():
        candidate = local / name
        if not candidate.is_file():
            raise FileNotFoundError(f"本地来源目录缺少 {name}：{local}")
        with candidate.open("rb") as stream:
            yield stream
        return
    if local.is_file() and local.suffix.lower() == ".zip":
        with zipfile.ZipFile(local) as archive:
            # name 来自固定白名单且无路径分隔符，只读根目录精确条目，天然规避 zip-slip。
            if name not in archive.namelist():
                raise FileNotFoundError(f"ZIP 根目录缺少精确文件名 {name}：{local}")
            with archive.open(name) as stream:
                yield stream
        return
    if local.is_file() and local.name == name:
        with local.open("rb") as stream:
            yield stream
        return
    raise FileNotFoundError(f"来源不存在或不包含 {name}（支持本地目录、.zip 或 URL）：{source}")


def fetch_assets(
    source: str | None,
    data_dir: Path,
    files: list[str],
    expected: dict[str, str],
    *,
    force: bool = False,
    timeout: float = 120.0,
    verify_only: bool = False,
) -> dict[str, str]:
    unknown = set(files) - set(ASSET_NAMES)
    if unknown:
        raise ValueError(f"不支持的数据资产名：{sorted(unknown)}")
    data_dir = Path(data_dir)
    results = {}
    for name in files:
        expected_hex = _sha256_hex(expected[name])
        dest = data_dir / name
        if dest.is_file() and not force:
            if hash_file(dest) == expected_hex:
                results[name] = "verified-existing" if verify_only else "skipped-existing"
                continue
            if verify_only:
                raise ValueError(f"已有文件 {dest} 的 SHA-256 与预期不符（未修改文件）")
            raise FileExistsError(f"{dest} 已存在且与预期 SHA-256 不同；确认覆盖请加 --force")
        if verify_only:
            raise FileNotFoundError(f"待校验文件不存在：{dest}")
        if not source:
            raise ValueError("拉取模式必须提供 --source（本地目录、.zip 或 URL）")

        data_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=str(data_dir))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            digest = hashlib.sha256()
            with _open_source_stream(source, name, timeout) as src, tmp_path.open("wb") as out:
                while chunk := src.read(CHUNK_BYTES):
                    digest.update(chunk)
                    out.write(chunk)
            actual = digest.hexdigest()
            if actual != expected_hex:
                raise ValueError(
                    f"SHA-256 校验失败：{name} 期望 {expected_hex}、实得 {actual}；已丢弃临时文件，未改动正式文件"
                )
            if os.name != "nt":
                # mkstemp 默认 0600，容器非 root 用户只读挂载会触发 PermissionError。
                os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, dest)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()
        results[name] = "fetched"
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="拉取并 SHA-256 校验 Reflow 运行时数据资产")
    parser.add_argument("--source", help="本地目录、本地 .zip 或 Release 资产 URL 前缀")
    parser.add_argument(
        "--data-dir", type=Path, default=None,
        help="目标数据目录（默认取 LOL_RAG_DATA_DIR，未设则为包内 src/lol_agent/rag）",
    )
    parser.add_argument("--files", nargs="+", choices=ASSET_NAMES, default=list(ASSET_NAMES))
    parser.add_argument("--sha256", action="append", default=[], help="形如 knowledge.json=64位hex，可重复")
    parser.add_argument("--manifest", type=Path, help="JSON 文件：{文件名: sha256} 或 {sha256: {...}}")
    parser.add_argument("--force", action="store_true", help="允许原子替换已存在但哈希不同的目标文件")
    parser.add_argument("--verify-only", action="store_true", help="不下载，只校验目标目录已有文件")
    parser.add_argument("--timeout", type=float, default=120.0, help="单文件 URL 连接超时秒数（默认 120）")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.verify_only and not args.source:
        parser.error("拉取模式必须提供 --source（或使用 --verify-only 仅校验本地文件）")
    data_dir = args.data_dir
    if data_dir is None:
        env_dir = os.environ.get("LOL_RAG_DATA_DIR", "").strip()
        data_dir = Path(env_dir).expanduser() if env_dir else PKG_RAG_DIR
    try:
        expected = _expected_hashes(args)
        results = fetch_assets(
            args.source, data_dir, list(args.files), expected,
            force=args.force, timeout=args.timeout, verify_only=args.verify_only,
        )
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"数据资产处理失败：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"data_dir": str(data_dir), "results": results}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
