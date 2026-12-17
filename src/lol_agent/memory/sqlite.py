import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from lol_agent.memory.player_profile import PLAYER_PROFILE, PlayerProfiles
from lol_agent.memory.traces import SessionTraces


_SESSION_LOCK_TIMEOUT = 5.0


def _connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    return db


def _acquire(handle):
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        if handle.read(1) == b"":
            handle.seek(0)
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release(handle):
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _lock_file(path, timeout=_SESSION_LOCK_TIMEOUT):
    """Cross-process lock so a session checkpoint is updated by one request at a time."""
    from .backend import MemoryBusy

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    deadline = time.monotonic() + timeout
    acquired = False
    try:
        while True:
            try:
                _acquire(handle)
                acquired = True
                break
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    raise MemoryBusy("此会话正在处理另一项请求，请稍后重试。") from None
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            try:
                _release(handle)
            except OSError:
                pass
        handle.close()


class Memory:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "players.sqlite3"
        self.checkpoints = root / "sessions.sqlite3"
        self.lock_dir = root / "locks"
        with closing(_connect(self.path)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1, 2}:
                raise RuntimeError("不支持的记忆数据库版本")
            for successor in range(version + 1, 3):
                migration = Path(__file__).with_name("migrations") / f"{successor:03d}.sql"
                db.executescript("BEGIN;\n" + migration.read_text("utf-8") + "\nCOMMIT;")
        self.traces = SessionTraces(self._trace_transaction)
        self.profiles = PlayerProfiles(self._trace_transaction)

    def close(self):
        """SQLite already closes each connection when its operation ends."""

    @contextmanager
    def _trace_transaction(self):
        with closing(_connect(self.path)) as db, db, closing(db.cursor()) as cursor:
            yield cursor

    @contextmanager
    def saver(self):
        with SqliteSaver.from_conn_string(str(self.checkpoints)) as saver:
            yield saver

    @contextmanager
    def session(self, key: str, days: int):
        with _lock_file(self.lock_dir / f"{key}.lock"), self.saver() as saver:
            self.touch(key, saver, days)
            yield saver

    def forget_session(self, key: str):
        with _lock_file(self.lock_dir / f"{key}.lock"), self.saver() as saver:
            saver.delete_thread(key)
        self.traces.forget(key)

    def goal(self, user: str) -> str | None:
        with closing(_connect(self.path)) as db:
            row = db.execute("SELECT value FROM facts WHERE user_key=? AND name='goal'", (user,)).fetchone()
            return row[0] if row else None

    def touch(self, key: str, saver, days: int):
        now = int(time.time())
        with closing(_connect(self.path)) as db, db:
            row = db.execute("SELECT touched FROM sessions WHERE thread=?", (key,)).fetchone()
            if row and row[0] < now - days * 86400:
                saver.delete_thread(key)
            db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?)", (key, now))

    def prune(self, days: int):
        """Delete expired sessions; a session in use is locked and skipped."""
        from .backend import MemoryBusy

        cutoff = int(time.time()) - days * 86400
        with _lock_file(self.lock_dir / "prune.lock"), closing(_connect(self.path)) as db, db, self.saver() as saver:
            for (thread,) in list(db.execute("SELECT thread FROM sessions WHERE touched < ?", (cutoff,))):
                try:
                    with _lock_file(self.lock_dir / f"{thread}.lock", timeout=1.0):
                        db.execute("DELETE FROM sessions WHERE thread=? AND touched < ?", (thread, cutoff))
                        saver.delete_thread(thread)
                except MemoryBusy:
                    continue
            db.execute("DELETE FROM approvals WHERE recorded_at < datetime(?,'unixepoch')", (cutoff,))
            db.execute("DELETE FROM facts WHERE updated_at < datetime(?,'unixepoch') AND name <> ?", (cutoff, PLAYER_PROFILE))
        self.traces.prune(days)

    def decide(self, user: str, operation: str, action: str, approved: bool, goal: str | None = None):
        with closing(_connect(self.path)) as db, db:
            written = db.execute(
                "INSERT OR IGNORE INTO approvals(operation,user_key,action,approved) VALUES(?,?,?,?)",
                (operation, user, action, approved),
            )
            if written.rowcount and approved and goal is not None:
                db.execute("INSERT OR REPLACE INTO facts(user_key,name,value) VALUES(?, 'goal', ?)", (user, goal))

    def forget_goal(self, user: str):
        with closing(_connect(self.path)) as db, db:
            db.execute("DELETE FROM facts WHERE user_key=? AND name='goal'", (user,))
