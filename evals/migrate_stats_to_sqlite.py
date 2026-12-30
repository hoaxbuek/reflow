"""一次性迁移：把 patch_data/*.json 与 lol101/*.json 导入 src/lol_agent/rag/stats.sqlite3 并移除大 JSON。

安全顺序：备份到 var/backup_before_sqlite/ -> 临时文件建库并校验 -> 原子替换正式 sqlite -> 删源 JSON（备份保留）。
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from lol_agent.rag.stats_store import (
    DEFAULT_DB_PATH,
    Lol101Store,
    OpggStore,
    ensure_schema,
    import_lol101_snapshot,
    import_opgg_payload,
)

ROOT = Path(__file__).resolve().parents[1]
RAG_DIR = ROOT / "src" / "lol_agent" / "rag"
BACKUP_DIR = ROOT / "var" / "backup_before_sqlite"


def main() -> int:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    json_files = []
    for sub in ("patch_data", "lol101"):
        src_dir = RAG_DIR / sub
        if not src_dir.is_dir():
            continue
        for p in sorted(src_dir.glob("*.json")):
            dest = BACKUP_DIR / sub / p.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            json_files.append((sub, p))
    print(f"已备份 {len(json_files)} 个 JSON 到 {BACKUP_DIR}", flush=True)

    tmp_db = DEFAULT_DB_PATH.with_suffix(".sqlite3.migrating")
    if tmp_db.exists():
        tmp_db.unlink()
    ensure_schema(tmp_db)

    imported = {"opgg_matchups": 0, "lol101_cards": 0}
    with closing(sqlite3.connect(str(tmp_db))) as db:
        for sub, p in json_files:
            payload = json.loads(p.read_text("utf-8"))
            if sub == "patch_data":
                n = import_opgg_payload(db, payload)
                imported["opgg_matchups"] += n
                print(f"  导入 OP.GG {p.name}: matchups={n}", flush=True)
            else:
                lanes_n, cards_n = import_lol101_snapshot(db, payload)
                imported["lol101_cards"] += cards_n
                print(f"  导入 101 {p.name}: lanes={lanes_n}, cards={cards_n}", flush=True)
        db.commit()
        db.execute("VACUUM")

    # 用只读 Store 验证临时库数据完整可用后再替换正式库。
    tmp_store = OpggStore(tmp_db)
    tmp_101 = Lol101Store(tmp_db)
    assert tmp_store.count_matchups("26.24") >= 13000 or imported["opgg_matchups"] == 0
    if any(sub == "lol101" for sub, _ in json_files):
        assert imported["lol101_cards"] > 4000
    print(f"临时库校验通过：大小 {tmp_db.stat().st_size / 1024 / 1024:.2f} MB；"
          f"lol101 总卡数 {sum(tmp_101.count_cards(v) for v in tmp_101.available_versions())}", flush=True)

    tmp_db.replace(DEFAULT_DB_PATH)

    # 迁移成功后移走源码内大 JSON（备份已在 var/ 中）。
    for sub, p in json_files:
        p.unlink()
    for sub in ("patch_data", "lol101"):
        d = RAG_DIR / sub
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()

    final_store, final_101 = OpggStore(DEFAULT_DB_PATH), Lol101Store(DEFAULT_DB_PATH)
    print(f"完成：正式库 {DEFAULT_DB_PATH}（{DEFAULT_DB_PATH.stat().st_size / 1024 / 1024:.2f} MB），"
          f"101 版本 {final_101.available_versions()}，OP.GG 版本线 {final_store.available_lines()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
