CREATE TABLE IF NOT EXISTS facts (
    user_key TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_key, name)
);
CREATE TABLE IF NOT EXISTS sessions (
    thread TEXT PRIMARY KEY,
    touched INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    operation TEXT PRIMARY KEY,
    user_key TEXT NOT NULL,
    action TEXT NOT NULL,
    approved INTEGER NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
PRAGMA user_version = 1;
