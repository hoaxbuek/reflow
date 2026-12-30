import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from lol_agent.core.config import Settings
from lol_agent.memory.backend import build_memory
from lol_agent.memory.traces import cutoff_ms


def _read_only(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False))


def _restore_thread(source, target, config):
    if target.get_tuple(config) is not None:
        return False
    checkpoints = list(source.list(config))
    try:
        for item in reversed(checkpoints):
            saved = target.put(item.parent_config or config, item.checkpoint, item.metadata,
                               item.checkpoint["channel_versions"])
            writes = defaultdict(list)
            for task, channel, value in item.pending_writes or []:
                writes[task].append((channel, value))
            for task, updates in writes.items():
                target.put_writes(saved, updates, task)
    except Exception:
        target.delete_thread(config["configurable"]["thread_id"])
        raise
    return bool(checkpoints)


def import_sqlite_memory(settings: Settings, directory: Path) -> dict[str, int]:
    if settings.memory_backend != "mysql-redis":
        raise ValueError("请将 LOL_MEMORY_BACKEND 设置为 mysql-redis 再迁移")
    players = directory / "players.sqlite3"
    if not players.is_file():
        raise ValueError("源目录没有 players.sqlite3")
    with closing(build_memory(settings)) as memory:
        with _read_only(players) as db, memory.transaction() as cursor:
            facts = (
                cursor.executemany(
                    "INSERT INTO reflow_memory_facts(user_key,name,value,updated_at) VALUES(%s,%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE value=reflow_memory_facts.value",
                    list(
                        db.execute(
                            "SELECT user_key,name,value,updated_at FROM facts WHERE name NOT IN ('goal', "
                            "'player_profile')"
                        )
                    ),
                )
                or 0
            )
            approvals = cursor.executemany(
                "INSERT INTO reflow_memory_approvals(operation,user_key,action,approved,recorded_at) "
                "VALUES(%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE approved=reflow_memory_approvals.approved",
                list(db.execute("SELECT operation,user_key,action,approved,recorded_at FROM approvals")),
            ) or 0
            cutoff = int(time.time()) - settings.retention_days * 86400
            threads = [row[0] for row in db.execute("SELECT thread FROM sessions WHERE touched >= ?", (cutoff,))]
            traces = 0
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reflow_session_traces'").fetchone():
                columns = ("event_key,user_key,thread_key,trace_id,kind,started_ms,finished_ms,"
                           "status,request_json,result_json")
                traces = cursor.executemany(
                    f"INSERT INTO reflow_session_traces({columns}) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE event_key=reflow_session_traces.event_key",
                    list(db.execute(f"SELECT {columns} FROM reflow_session_traces WHERE started_ms>=? ORDER BY id",
                                    (cutoff_ms(settings.retention_days),))),
                ) or 0

        sessions = 0
        checkpoints = directory / "sessions.sqlite3"
        if checkpoints.is_file():
            with _read_only(checkpoints) as db, memory.saver() as target:
                source = SqliteSaver(db)
                for thread in threads:
                    config = {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}
                    with memory.lock_session(thread):
                        sessions += _restore_thread(source, target, config)
        return {"facts": facts, "approvals": approvals, "sessions": sessions, "traces": traces}
