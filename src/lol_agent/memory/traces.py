import json
from time import time_ns
from uuid import uuid4


def now_ms() -> int:
    return time_ns() // 1_000_000


def cutoff_ms(days: int) -> int:
    return now_ms() - days * 86_400_000


class SessionTraces:
    def __init__(self, transaction, placeholder="?"):
        self.transaction = transaction
        self.placeholder = placeholder

    def _execute(self, cursor, sql, parameters):
        cursor.execute(sql.replace("?", self.placeholder), parameters)

    def start(self, user: str, thread: str, trace_id: str, kind: str, request: dict, result: dict | None = None) -> int:
        with self.transaction() as cursor:
            self._execute(cursor, "UPDATE reflow_session_traces SET status='incomplete' "
                          "WHERE user_key=? AND thread_key=? AND status='running' AND started_ms<?",
                          (user, thread, now_ms() - 600_000))
            self._execute(
                cursor,
                "INSERT INTO reflow_session_traces "
                "(event_key, user_key, thread_key, trace_id, kind, started_ms, status, request_json, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                (
                    uuid4().hex,
                    user,
                    thread,
                    trace_id,
                    kind,
                    now_ms(),
                    json.dumps(request, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False) if result else None,
                ),
            )
            return cursor.lastrowid

    def finish(self, entry_id: int, status: str, result: dict):
        with self.transaction() as cursor:
            self._execute(cursor, "UPDATE reflow_session_traces SET status=?, finished_ms=?, result_json=? WHERE id=?",
                          (status, now_ms(), json.dumps(result, ensure_ascii=False), entry_id))

    def record_replay(self, user: str, thread: str, trace_id: str, result: dict):
        stamp = now_ms()
        kind = "replay_clip" if result.get("clip") else "replay_file"
        with self.transaction() as cursor:
            self._execute(
                cursor,
                "INSERT INTO reflow_session_traces "
                "(event_key, user_key, thread_key, trace_id, kind, started_ms, finished_ms, status, "
                "request_json, result_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'completed', '{}', ?)",
                (uuid4().hex, user, thread, trace_id, kind, stamp, stamp, json.dumps(result, ensure_ascii=False)),
            )

    def latest_replay_refs(self, user: str, thread: str, days: int, *, match_id: str, server: str) -> list[str]:
        with self.transaction() as cursor:
            self._execute(
                cursor,
                "SELECT trace_id, result_json FROM reflow_session_traces WHERE id IN ("
                "SELECT MAX(id) FROM reflow_session_traces WHERE user_key=? AND thread_key=? AND started_ms>=? "
                "AND kind IN ('replay_file', 'replay_clip') GROUP BY kind) ORDER BY id ASC",
                (user, thread, cutoff_ms(days)),
            )
            rows = cursor.fetchall()
        refs = []
        for trace_id, raw in rows:
            match = json.loads(raw)["match"]
            if (match["match_id"], match["server"]) == (match_id, server):
                refs.append(trace_id)
        return refs

    def record_context(self, entry_id: int, result: dict):
        with self.transaction() as cursor:
            self._execute(cursor, "UPDATE reflow_session_traces SET result_json=? WHERE id=? AND status='running'",
                          (json.dumps(result, ensure_ascii=False), entry_id))

    def latest_task_note(self, user: str, thread: str, days: int):
        with self.transaction() as cursor:
            self._execute(cursor, "SELECT JSON_EXTRACT(result_json, '$.task_note') FROM reflow_session_traces "
                          "WHERE user_key=? AND thread_key=? AND started_ms>=? "
                          "AND status NOT IN ('running', 'incomplete', 'rejected') "
                          "AND JSON_EXTRACT(result_json, '$.task_note') IS NOT NULL ORDER BY id DESC LIMIT 1",
                          (user, thread, cutoff_ms(days)))
            row = cursor.fetchone()
        return json.loads(row[0]) if row else None

    def page(self, user: str, thread: str, days: int, *, limit: int, before: int | None, trace_id: str | None):
        clauses = ["user_key=?", "thread_key=?", "started_ms>=?"]
        parameters = [user, thread, cutoff_ms(days)]
        if before is not None:
            clauses.append("id<?")
            parameters.append(before)
        if trace_id is not None:
            clauses.append("trace_id=?")
            parameters.append(trace_id)
        with self.transaction() as cursor:
            self._execute(
                cursor,
                f"SELECT id, trace_id, kind, started_ms, finished_ms, status, request_json, result_json "
                f"FROM reflow_session_traces WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                (*parameters, limit + 1),
            )
            rows = cursor.fetchall()
        entries = [{"id": row[0], "trace_id": row[1], "kind": row[2], "started_ms": row[3],
                    "finished_ms": row[4], "status": row[5], "request": json.loads(row[6]),
                    "result": json.loads(row[7]) if row[7] is not None else None} for row in rows[:limit]]
        return {"entries": entries, "next_before": entries[-1]["id"] if len(rows) > limit else None}

    def forget(self, thread: str):
        with self.transaction() as cursor:
            self._execute(cursor, "DELETE FROM reflow_session_traces WHERE thread_key=?", (thread,))

    def prune(self, days: int):
        with self.transaction() as cursor:
            self._execute(cursor, "DELETE FROM reflow_session_traces WHERE started_ms<?", (cutoff_ms(days),))
