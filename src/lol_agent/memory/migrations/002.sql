CREATE TABLE IF NOT EXISTS reflow_session_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    user_key TEXT NOT NULL,
    thread_key TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    started_ms INTEGER NOT NULL,
    finished_ms INTEGER,
    status TEXT NOT NULL,
    request_json TEXT NOT NULL,
    result_json TEXT
);
CREATE INDEX IF NOT EXISTS trace_owner_thread ON reflow_session_traces (user_key, thread_key, id);
CREATE INDEX IF NOT EXISTS trace_thread ON reflow_session_traces (thread_key);
CREATE INDEX IF NOT EXISTS trace_expiry ON reflow_session_traces (started_ms);
PRAGMA user_version = 2;
