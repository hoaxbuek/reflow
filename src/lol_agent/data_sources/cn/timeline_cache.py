"""Per-account archive of the frames published by the post-game LCU endpoint."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager

from lol_agent.security.identity import user_key


@contextmanager
def archive(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "match-history.sqlite3", timeout=5.0)) as db:
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS matches (
            owner TEXT NOT NULL, game_id TEXT NOT NULL, summary TEXT NOT NULL,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(owner, game_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS history_owners (
            owner TEXT PRIMARY KEY, user_key TEXT NOT NULL, updated_ms INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS history_owners_user ON history_owners(user_key)")
        db.execute("""CREATE TABLE IF NOT EXISTS timeline_games (
            owner TEXT NOT NULL, game_id TEXT NOT NULL, metadata TEXT NOT NULL,
            saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(owner, game_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS timeline_frames (
            owner TEXT NOT NULL, game_id TEXT NOT NULL, timestamp_ms INTEGER NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(owner, game_id, timestamp_ms),
            FOREIGN KEY(owner, game_id) REFERENCES timeline_games ON DELETE CASCADE)""")
        yield db


def register_owner(db, owner, user):
    """Remember which access user last synced an account-scoped cache namespace."""
    with db:
        db.execute(
            "INSERT INTO history_owners(owner,user_key,updated_ms) VALUES(?,?,?) "
            "ON CONFLICT(owner) DO UPDATE SET user_key=excluded.user_key, updated_ms=excluded.updated_ms",
            (owner, user_key(user), int(time.time() * 1000)),
        )


def owners_for_user(db, user):
    """Resolve cache namespaces for a user without needing a live client account.

    Newer caches record owner -> user mappings. Legacy caches only contain the
    hashed owner; when the directory has exactly one namespace it is safe to use,
    keeping offline cached review available after upgrading.
    """
    rows = db.execute(
        "SELECT owner FROM history_owners WHERE user_key=? ORDER BY updated_ms DESC",
        (user_key(user),),
    ).fetchall()
    if rows:
        return [row[0] for row in rows]
    owners = {row[0] for row in db.execute("SELECT owner FROM timeline_games")}
    owners.update(row[0] for row in db.execute("SELECT owner FROM matches"))
    return list(owners) if len(owners) == 1 else []


def save_history(db, owner, rows):
    """Persist the LCU recent-match summaries used when the client is offline."""
    saved = 0
    with db:
        for row in rows or []:
            if not isinstance(row, dict) or row.get("game_id") is None:
                continue
            db.execute(
                "INSERT INTO matches(owner,game_id,summary,last_seen) VALUES(?,?,?,CURRENT_TIMESTAMP) "
                "ON CONFLICT(owner,game_id) DO UPDATE SET summary=excluded.summary, last_seen=CURRENT_TIMESTAMP",
                (owner, str(row["game_id"]), json.dumps(row, ensure_ascii=False)),
            )
            saved += 1
    return saved


def read_history(db, owner):
    entries = []
    for (raw,) in db.execute("SELECT summary FROM matches WHERE owner=?", (owner,)):
        try:
            item = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict) and item.get("game_id") is not None:
            entries.append(item)
    return entries


def read_metadata(db, owner):
    """Return saved timeline metadata keyed by game id without loading frames."""
    entries = {}
    for game_id, raw in db.execute("SELECT game_id, metadata FROM timeline_games WHERE owner=?", (owner,)):
        try:
            metadata = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(metadata, dict):
            entries[str(game_id)] = metadata
    return entries


def known_games(db, owner, days):
    with db:
        db.execute("DELETE FROM timeline_games WHERE saved_at < datetime('now', ?)", (f"-{days} days",))
    return {row[0] for row in db.execute("SELECT game_id FROM timeline_games WHERE owner=?", (owner,))}


def previous_game_ids(db, owner, days):
    # Recover games indexed by earlier releases even if LCU's recent list shrinks.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='matches'").fetchone():
        return []
    columns = {row[1] for row in db.execute("PRAGMA table_info(matches)")}
    if not {"game_id", "owner", "last_seen"} <= columns:
        return []
    with db:
        db.execute("DELETE FROM matches WHERE last_seen < datetime('now', ?)", (f"-{days} days",))
    return [row[0] for row in db.execute("SELECT game_id FROM matches WHERE owner=?", (owner,))]


def save_timeline(db, owner, metadata, frames):
    key = (owner, str(metadata["game_id"]))
    with db:
        inserted = db.execute("INSERT OR IGNORE INTO timeline_games(owner,game_id,metadata) VALUES(?,?,?)",
                              (*key, json.dumps(metadata, ensure_ascii=False)))
        if not inserted.rowcount:
            return False
        db.executemany("INSERT INTO timeline_frames VALUES(?,?,?,?)",
                       ((*key, f["timestamp"], json.dumps(f, ensure_ascii=False)) for f in frames))
    return True


def update_timeline_metadata(db, owner, metadata):
    with db:
        db.execute("UPDATE timeline_games SET metadata=? WHERE owner=? AND game_id=?",
                   (json.dumps(metadata, ensure_ascii=False), owner, str(metadata["game_id"])))


def read_timeline(db, owner, game_id):
    key = (owner, str(game_id))
    row = db.execute("SELECT metadata FROM timeline_games WHERE owner=? AND game_id=?", key).fetchone()
    if not row:
        return None
    frames = db.execute("SELECT payload FROM timeline_frames WHERE owner=? AND game_id=? ORDER BY timestamp_ms", key)
    return json.loads(row[0]), [json.loads(f[0]) for f in frames]
