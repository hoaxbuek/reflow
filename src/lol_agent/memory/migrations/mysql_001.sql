CREATE TABLE IF NOT EXISTS reflow_memory_facts (
    user_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    name VARCHAR(64) NOT NULL,
    value TEXT NOT NULL,
    updated_at DATETIME(6) NOT NULL,
    PRIMARY KEY (user_key, name),
    INDEX (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS reflow_memory_approvals (
    operation VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    user_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    action VARCHAR(64) NOT NULL,
    approved BOOLEAN NOT NULL,
    recorded_at DATETIME(6) NOT NULL,
    INDEX (recorded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
