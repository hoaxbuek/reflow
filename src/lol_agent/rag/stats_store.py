"""版本化统计/攻略数据的 SQLite 仓储层：替代多 MB 大 JSON 整份加载，按索引行级只读查询。

包含：
- OP.GG 对位胜率与出装矩阵（opgg_* 表）；
- 101 国服快照（lol101_* 表：元数据字典、英雄分路占比摘要、分路出装符文路线详情、对位攻略卡）。
写入由离线构建/拉取脚本调用 import_* 完成；运行时使用 OpggStore / Lol101Store 只读连接查询，线程安全。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from lol_agent.rag.data_paths import missing_asset_hint, stats_db_path

DEFAULT_DB_PATH = Path(__file__).with_name("stats.sqlite3")

_PATCH_ROLE_TO_POS = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MID": "MIDDLE", "MIDDLE": "MIDDLE",
    "ADC": "BOTTOM", "BOTTOM": "BOTTOM", "SUPPORT": "UTILITY", "UTILITY": "UTILITY",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS opgg_meta (
    patch_line TEXT PRIMARY KEY,
    meta_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opgg_roles (
    patch_line TEXT NOT NULL,
    champ TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    PRIMARY KEY (patch_line, champ)
);
CREATE TABLE IF NOT EXISTS opgg_matchups (
    patch_line TEXT NOT NULL,
    hero TEXT NOT NULL,
    role TEXT NOT NULL,
    opponent TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    PRIMARY KEY (patch_line, hero, role, opponent)
);
CREATE INDEX IF NOT EXISTS idx_opgg_mu_reverse ON opgg_matchups(patch_line, role, opponent);
CREATE TABLE IF NOT EXISTS opgg_builds (
    patch_line TEXT NOT NULL,
    hero TEXT NOT NULL,
    role TEXT NOT NULL,
    build_json TEXT NOT NULL,
    PRIMARY KEY (patch_line, hero, role)
);
CREATE TABLE IF NOT EXISTS lol101_meta (
    version TEXT PRIMARY KEY,
    meta_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lol101_hero_summary (
    version TEXT NOT NULL,
    hero_id INTEGER NOT NULL,
    lane_stats_json TEXT NOT NULL,
    PRIMARY KEY (version, hero_id)
);
CREATE TABLE IF NOT EXISTS lol101_lanes (
    version TEXT NOT NULL,
    hero_id INTEGER NOT NULL,
    lane TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (version, hero_id, lane)
);
CREATE TABLE IF NOT EXISTS lol101_matchups (
    version TEXT NOT NULL,
    hero_id INTEGER NOT NULL,
    lane TEXT NOT NULL,
    opponent_id INTEGER NOT NULL,
    card_json TEXT NOT NULL,
    PRIMARY KEY (version, hero_id, lane, opponent_id)
);
CREATE TABLE IF NOT EXISTS hex_meta (
    version TEXT PRIMARY KEY,
    meta_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hex_augment_rank (
    version TEXT NOT NULL,
    augment_id INTEGER NOT NULL,
    winrate REAL NOT NULL,
    lift REAL NOT NULL,
    sample INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, augment_id)
);
CREATE INDEX IF NOT EXISTS idx_hex_augment_rank_lift ON hex_augment_rank(version, lift DESC);
CREATE TABLE IF NOT EXISTS hex_hero_rank (
    version TEXT NOT NULL,
    champion_id INTEGER NOT NULL,
    winrate REAL NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, champion_id)
);
CREATE TABLE IF NOT EXISTS hex_hero_augment (
    version TEXT NOT NULL,
    champion_id INTEGER NOT NULL,
    augment_id INTEGER NOT NULL,
    winrate REAL NOT NULL,
    lift REAL NOT NULL,
    sample INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, champion_id, augment_id)
);
CREATE INDEX IF NOT EXISTS idx_hex_hero_aug_lift ON hex_hero_augment(version, champion_id, lift DESC);
CREATE TABLE IF NOT EXISTS hex_augment_heroes (
    version TEXT NOT NULL,
    augment_id INTEGER NOT NULL,
    champion_id INTEGER NOT NULL,
    winrate REAL NOT NULL,
    lift REAL NOT NULL,
    sample INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, augment_id, champion_id)
);
CREATE INDEX IF NOT EXISTS idx_hex_aug_heroes_lift ON hex_augment_heroes(version, augment_id, lift DESC);
CREATE TABLE IF NOT EXISTS hex_augment_timing (
    version TEXT NOT NULL,
    augment_id INTEGER NOT NULL,
    stage INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, augment_id, stage)
);
CREATE TABLE IF NOT EXISTS hex_augment_synergy (
    version TEXT NOT NULL,
    augment_id INTEGER NOT NULL,
    partner_augment_id INTEGER NOT NULL,
    lift REAL NOT NULL,
    sample INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, augment_id, partner_augment_id)
);
CREATE INDEX IF NOT EXISTS idx_hex_syn_lift ON hex_augment_synergy(version, augment_id, lift DESC);
CREATE TABLE IF NOT EXISTS hex_hero_detail (
    version TEXT NOT NULL,
    champion_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (version, champion_id, kind)
);
CREATE TABLE IF NOT EXISTS hex_progress (
    version TEXT NOT NULL,
    task_kind TEXT NOT NULL,
    item_id TEXT NOT NULL,
    PRIMARY KEY (version, task_kind, item_id)
);
"""


def normalize_patch_payload(payload: dict) -> dict:
    """把 OP.GG 原始分路 MID/ADC/SUPPORT 映射为项目 Position，映射严格单射无键覆盖。"""
    roles = {}
    for champ, rs in (payload.get("roles") or {}).items():
        out_rs = []
        for r in rs or []:
            pr = _PATCH_ROLE_TO_POS.get(r, r)
            if pr not in out_rs:
                out_rs.append(pr)
        roles[champ] = out_rs
    matchups = {}
    for k, v in (payload.get("matchups") or {}).items():
        parts = k.split("|")
        if len(parts) == 3:
            parts[1] = _PATCH_ROLE_TO_POS.get(parts[1], parts[1])
            k = "|".join(parts)
        matchups[k] = v
    builds = {}
    for k, v in (payload.get("builds") or {}).items():
        parts = k.split("|")
        if len(parts) == 2:
            parts[1] = _PATCH_ROLE_TO_POS.get(parts[1], parts[1])
            k = "|".join(parts)
        builds[k] = v
    return {**payload, "roles": roles, "matchups": matchups, "builds": builds}


def ensure_schema(db_path: str | Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(db_path), timeout=30)) as db:
        db.executescript(_SCHEMA)
        db.commit()


def _jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def import_opgg_payload(conn: sqlite3.Connection, payload: dict) -> int:
    """写入一个 OP.GG 版本（覆盖该 patch_line 旧行，不影响其他版本）；返回 matchups 行数。"""
    norm = normalize_patch_payload(payload)
    line = norm["patch_line"]
    with conn:
        conn.execute("DELETE FROM opgg_meta WHERE patch_line=?", (line,))
        conn.execute("DELETE FROM opgg_roles WHERE patch_line=?", (line,))
        conn.execute("DELETE FROM opgg_matchups WHERE patch_line=?", (line,))
        conn.execute("DELETE FROM opgg_builds WHERE patch_line=?", (line,))
        meta = {k: norm.get(k) for k in ("patch", "patch_line", "region", "tier_filter", "queue", "fetched_at")}
        conn.execute("INSERT INTO opgg_meta(patch_line, meta_json) VALUES(?,?)", (line, _jdump(meta)))
        conn.executemany(
            "INSERT INTO opgg_roles(patch_line, champ, roles_json) VALUES(?,?,?)",
            [(line, c, _jdump(rs)) for c, rs in norm["roles"].items()],
        )
        mu_rows = []
        for k, st in norm["matchups"].items():
            h, r, o = k.split("|")
            mu_rows.append((line, h, r, o, _jdump(st)))
        conn.executemany("INSERT INTO opgg_matchups VALUES(?,?,?,?,?)", mu_rows)
        b_rows = []
        for k, b in norm["builds"].items():
            h, r = k.split("|")
            b_rows.append((line, h, r, _jdump(b)))
        conn.executemany("INSERT INTO opgg_builds VALUES(?,?,?,?)", b_rows)
    return len(mu_rows)


def import_lol101_snapshot(conn: sqlite3.Connection, snap: dict) -> tuple[int, int]:
    """写入一个 101 版本快照字典（覆盖该 version 旧行）；返回 (分路组合数, 对位卡数)。"""
    ver = snap["version_id"]
    meta = {k: snap.get(k) for k in ("version_id", "version_public_date", "tier_label",
                                    "source", "source_url", "fetched_at")}
    meta["dictionaries"] = snap.get("dictionaries") or {}
    meta["rankings"] = snap.get("rankings") or {}
    lane_rows, sum_rows, card_rows = [], [], []
    for cid_str, hero in (snap.get("heroes") or {}).items():
        cid = int(cid_str)
        sum_rows.append((ver, cid, _jdump(hero.get("lane_stats") or {})))
        for lane, ln in (hero.get("lanes") or {}).items():
            detail = {k: v for k, v in ln.items() if k != "matchups"}
            lane_rows.append((ver, cid, lane, _jdump(detail)))
            for c in ln.get("matchups") or []:
                card_rows.append((ver, cid, lane, int(c["opponent_id"]), _jdump(c)))
    with conn:
        for table in ("lol101_meta", "lol101_hero_summary", "lol101_lanes", "lol101_matchups"):
            conn.execute(f"DELETE FROM {table} WHERE version=?", (ver,))
        conn.execute("INSERT INTO lol101_meta(version, meta_json) VALUES(?,?)", (ver, _jdump(meta)))
        conn.executemany("INSERT INTO lol101_hero_summary VALUES(?,?,?)", sum_rows)
        conn.executemany("INSERT INTO lol101_lanes VALUES(?,?,?,?)", lane_rows)
        conn.executemany("INSERT INTO lol101_matchups VALUES(?,?,?,?,?)", card_rows)
    return len(lane_rows), len(card_rows)


def _query_readonly(db_path: str | Path, sql: str, args: tuple = ()) -> list[tuple]:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(missing_asset_hint("stats.sqlite3", path.parent))
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        return db.execute(sql, args).fetchall()


class _ReadOnlyStore:
    """惰性解析默认 db_path：未显式传路径时每次访问都读取当前 LOL_RAG_DATA_DIR（兼容 .env 后加载）。"""

    def __init__(self, db_path: str | Path | None = None):
        self._explicit_db_path = Path(db_path) if db_path is not None else None

    @property
    def db_path(self) -> str:
        return str(stats_db_path(self._explicit_db_path))

    @db_path.setter
    def db_path(self, value: str | Path | None) -> None:
        self._explicit_db_path = Path(value) if value is not None else None

    def _query(self, sql: str, args: tuple = ()) -> list[tuple]:
        return _query_readonly(self.db_path, sql, args)


class OpggStore(_ReadOnlyStore):
    """OP.GG 矩阵只读访问器：实例只保存 db_path，不在内存驻留矩阵数据；每次查询开只读短连接。"""

    def available_lines(self) -> list[str]:
        return [r[0] for r in self._query("SELECT patch_line FROM opgg_meta")]

    def get_roles(self, line: str, champ: str) -> list[str]:
        rows = self._query("SELECT roles_json FROM opgg_roles WHERE patch_line=? AND champ=?", (line, champ))
        return json.loads(rows[0][0]) if rows else []

    def get_matchup(self, line: str, hero: str, role: str, opp: str) -> dict | None:
        rows = self._query(
            "SELECT stats_json FROM opgg_matchups WHERE patch_line=? AND hero=? AND role=? AND opponent=?",
            (line, hero, role, opp))
        return json.loads(rows[0][0]) if rows else None

    def get_build(self, line: str, hero: str, role: str) -> dict | None:
        rows = self._query("SELECT build_json FROM opgg_builds WHERE patch_line=? AND hero=? AND role=?",
                           (line, hero, role))
        return json.loads(rows[0][0]) if rows else None

    def lane_matchups_by_hero(self, line: str, hero: str, role: str) -> list[tuple[str, dict]]:
        rows = self._query(
            "SELECT opponent, stats_json FROM opgg_matchups WHERE patch_line=? AND hero=? AND role=?",
            (line, hero, role))
        return [(r[0], json.loads(r[1])) for r in rows]

    def lane_matchups_vs_hero(self, line: str, role: str, opp: str) -> list[tuple[str, dict]]:
        rows = self._query(
            "SELECT hero, stats_json FROM opgg_matchups WHERE patch_line=? AND role=? AND opponent=?",
            (line, role, opp))
        return [(r[0], json.loads(r[1])) for r in rows]

    def count_matchups(self, line: str) -> int:
        return self._query("SELECT COUNT(*) FROM opgg_matchups WHERE patch_line=?", (line,))[0][0]

    def all_roles_set(self, line: str) -> set[str]:
        out = set()
        for (rj,) in self._query("SELECT roles_json FROM opgg_roles WHERE patch_line=?", (line,)):
            out.update(json.loads(rj))
        return out

    def view(self, line: str) -> "OpggLineView":
        return OpggLineView(self, line)


class OpggLineView:
    """单个 OP.GG 版本的按需查询视图（SQLite 后端）。"""

    def __init__(self, store: OpggStore, line: str):
        self.store = store
        self.line = line

    def get_meta_value(self, key, default=None):
        rows = self.store._query("SELECT meta_json FROM opgg_meta WHERE patch_line=?", (self.line,))
        meta = json.loads(rows[0][0]) if rows else {}
        return meta.get(key, default)

    def roles_for(self, champ: str) -> list[str]:
        return self.store.get_roles(self.line, champ)

    def matchup(self, hero: str, role: str, opp: str) -> dict | None:
        return self.store.get_matchup(self.line, hero, role, opp)

    def build_for(self, champ: str, role: str) -> dict | None:
        return self.store.get_build(self.line, champ, role)

    def lane_entries_for_hero(self, role: str, hero: str) -> list[tuple[str, dict]]:
        return self.store.lane_matchups_by_hero(self.line, hero, role)

    def lane_entries_vs_hero(self, role: str, opp: str) -> list[tuple[str, dict]]:
        return self.store.lane_matchups_vs_hero(self.line, role, opp)


class DictOpggLineView:
    """与 OpggLineView 同接口的字典视图：用于纯函数单元测试传入小字典夹具。"""

    def __init__(self, payload: dict):
        self.payload = payload

    def get_meta_value(self, key, default=None):
        return self.payload.get(key, default)

    def roles_for(self, champ: str) -> list[str]:
        return (self.payload.get("roles") or {}).get(champ) or []

    def matchup(self, hero: str, role: str, opp: str) -> dict | None:
        return (self.payload.get("matchups") or {}).get(f"{hero}|{role}|{opp}")

    def build_for(self, champ: str, role: str) -> dict | None:
        return (self.payload.get("builds") or {}).get(f"{champ}|{role}")

    def lane_entries_for_hero(self, role: str, hero: str) -> list[tuple[str, dict]]:
        out = []
        for k, st in (self.payload.get("matchups") or {}).items():
            parts = k.split("|")
            if len(parts) == 3 and parts[0] == hero and parts[1] == role:
                out.append((parts[2], st))
        return out

    def lane_entries_vs_hero(self, role: str, opp: str) -> list[tuple[str, dict]]:
        out = []
        for k, st in (self.payload.get("matchups") or {}).items():
            parts = k.split("|")
            if len(parts) == 3 and parts[1] == role and parts[2] == opp:
                out.append((parts[0], st))
        return out


def list_patch_lines(provider) -> list[str]:
    """provider 为 OpggStore 时从 SQLite 读版本列表，为 dict 时从键取版本列表。"""
    if isinstance(provider, OpggStore):
        return provider.available_lines()
    return list(provider.keys())


def patch_line_view(provider, line: str) -> OpggLineView | DictOpggLineView:
    if isinstance(provider, OpggStore):
        return provider.view(line)
    payload = provider.get(line) or {}
    # 兼容测试里传入未规范化的原始 MID/ADC/SUPPORT 键的小字典
    if payload.get("roles") and any(r in ("MID", "ADC", "SUPPORT") for rs in payload["roles"].values() for r in rs):
        payload = normalize_patch_payload(payload)
    return DictOpggLineView(payload)


class Lol101Store(_ReadOnlyStore):
    """101 快照只读访问器：按版本/英雄/分路/对手主键查行，不整文件加载。"""

    def available_versions(self) -> list[str]:
        vers = [r[0] for r in self._query("SELECT version FROM lol101_meta")]
        return sorted(vers, key=lambda s: tuple(int(x) for x in s.split(".")), reverse=True)

    def get_meta(self, version: str) -> dict:
        rows = self._query("SELECT meta_json FROM lol101_meta WHERE version=?", (version,))
        return json.loads(rows[0][0]) if rows else {}

    def get_lane_stats(self, version: str, hero_id: int) -> dict:
        rows = self._query("SELECT lane_stats_json FROM lol101_hero_summary WHERE version=? AND hero_id=?",
                           (version, hero_id))
        return json.loads(rows[0][0]) if rows else {}

    def get_lane_detail(self, version: str, hero_id: int, lane: str) -> dict:
        rows = self._query("SELECT detail_json FROM lol101_lanes WHERE version=? AND hero_id=? AND lane=?",
                           (version, hero_id, lane))
        return json.loads(rows[0][0]) if rows else {}

    def get_card(self, version: str, hero_id: int, lane: str, opponent_id: int) -> dict | None:
        rows = self._query(
            "SELECT card_json FROM lol101_matchups WHERE version=? AND hero_id=? AND lane=? AND opponent_id=?",
            (version, hero_id, lane, opponent_id))
        return json.loads(rows[0][0]) if rows else None

    def list_lane_cards(self, version: str, hero_id: int, lane: str) -> list[dict]:
        rows = self._query(
            "SELECT card_json FROM lol101_matchups WHERE version=? AND hero_id=? AND lane=?",
            (version, hero_id, lane))
        return [json.loads(r[0]) for r in rows]

    def count_cards(self, version: str) -> int:
        return self._query("SELECT COUNT(*) FROM lol101_matchups WHERE version=?", (version,))[0][0]

    def view(self, version: str) -> "Lol101SnapshotView":
        return Lol101SnapshotView(self, version)


class Lol101SnapshotView:
    """供 lol101.format_* 使用的按需快照视图：元数据走内存小字典，卡片/详情按需查库。"""

    def __init__(self, store: Lol101Store, version: str):
        self.store = store
        self.version = version
        self._meta: dict | None = None

    def get(self, key, default=None):
        if self._meta is None:
            self._meta = self.store.get_meta(self.version)
        return self._meta.get(key, default)


def save_hex_meta(conn: sqlite3.Connection, version: str, meta: dict) -> None:
    with conn:
        conn.execute("DELETE FROM hex_meta WHERE version=?", (version,))
        conn.execute("INSERT INTO hex_meta(version, meta_json) VALUES(?,?)", (version, _jdump(meta)))
        conn.execute("INSERT OR REPLACE INTO hex_progress VALUES(?,?,?)", (version, "meta", "all"))


def replace_hex_partition(conn: sqlite3.Connection, version: str, task_kind: str, item_id: str,
                          delete_sql: str, delete_args: tuple, insert_sql: str, rows: list[tuple]) -> None:
    """先按分片键删除旧行再插入新行并记进度（避免部分行残留或重复）。"""
    with conn:
        conn.execute(delete_sql, delete_args)
        if rows:
            conn.executemany(insert_sql, rows)
        conn.execute("INSERT OR REPLACE INTO hex_progress VALUES(?,?,?)", (version, task_kind, item_id))


def load_hex_done_ids(conn: sqlite3.Connection, version: str, task_kind: str) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT item_id FROM hex_progress WHERE version=? AND task_kind=?", (version, task_kind))}


class Hex101Store(_ReadOnlyStore):
    """101 海克斯大乱斗快照只读访问器：按版本/英雄/强化主键查行，不整文件加载。"""

    def available_versions(self) -> list[str]:
        vers = [r[0] for r in self._query("SELECT version FROM hex_meta")]
        return sorted(vers, key=lambda s: tuple(int(x) for x in s.split(".")), reverse=True)

    def get_meta(self, version: str) -> dict:
        rows = self._query("SELECT meta_json FROM hex_meta WHERE version=?", (version,))
        return json.loads(rows[0][0]) if rows else {}

    def list_augment_rank(self, version: str) -> list[dict]:
        rows = self._query("SELECT data_json FROM hex_augment_rank WHERE version=? ORDER BY lift DESC", (version,))
        return [json.loads(r[0]) for r in rows]

    def list_hero_rank(self, version: str) -> list[dict]:
        rows = [json.loads(r[0]) for r in self._query(
            "SELECT data_json FROM hex_hero_rank WHERE version=?", (version,))]
        rows.sort(key=lambda d: int(d.get("rank") or 9999))
        return rows

    def get_hero_augment_rows(self, version: str, champion_id: int) -> list[dict]:
        rows = self._query("SELECT data_json FROM hex_hero_augment WHERE version=? AND champion_id=?",
                           (version, champion_id))
        return [json.loads(r[0]) for r in rows]

    def get_hero_augment_map(self, version: str, augment_ids: list[int]) -> dict[tuple[int, int], dict]:
        """批量取 (champion_id, augment_id) -> 该英雄持有该强化的统计行，供已选强化面板一次查全。"""
        ids = sorted({int(a) for a in augment_ids if a})
        out: dict[tuple[int, int], dict] = {}
        for start in range(0, len(ids), 200):
            chunk = ids[start:start + 200]
            placeholders = ",".join("?" * len(chunk))
            rows = self._query(
                f"SELECT champion_id, augment_id, data_json FROM hex_hero_augment "
                f"WHERE version=? AND augment_id IN ({placeholders})",
                (version, *chunk),
            )
            for champion_id, augment_id, raw in rows:
                out[(int(champion_id), int(augment_id))] = json.loads(raw)
        return out

    def get_augment_heroes(self, version: str, augment_id: int, limit: int = 5) -> list[dict]:
        rows = self._query(
            "SELECT data_json FROM hex_augment_heroes WHERE version=? AND augment_id=? ORDER BY lift DESC LIMIT ?",
            (version, augment_id, limit))
        return [json.loads(r[0]) for r in rows]

    def get_augment_timing(self, version: str, augment_id: int) -> list[dict]:
        rows = self._query(
            "SELECT data_json FROM hex_augment_timing WHERE version=? AND augment_id=? ORDER BY stage",
            (version, augment_id))
        return [json.loads(r[0]) for r in rows]

    def get_augment_synergy(self, version: str, augment_id: int, limit: int = 3) -> list[dict]:
        rows = self._query(
            "SELECT data_json FROM hex_augment_synergy WHERE version=? AND augment_id=? ORDER BY lift DESC LIMIT ?",
            (version, augment_id, limit))
        return [json.loads(r[0]) for r in rows]

    def get_hero_detail(self, version: str, champion_id: int, kind: str) -> dict:
        rows = self._query("SELECT data_json FROM hex_hero_detail WHERE version=? AND champion_id=? AND kind=?",
                           (version, champion_id, kind))
        return json.loads(rows[0][0]) if rows else {}

    def count_hero_augments(self, version: str) -> int:
        return self._query("SELECT COUNT(DISTINCT champion_id) FROM hex_hero_augment WHERE version=?", (version,))[0][0]

    def count_augment_ranks(self, version: str) -> int:
        return self._query("SELECT COUNT(*) FROM hex_augment_rank WHERE version=?", (version,))[0][0]

    def count_augment_timing(self, version: str) -> int:
        return self._query(
            "SELECT COUNT(DISTINCT augment_id) FROM hex_augment_timing WHERE version=?", (version,))[0][0]
