CREATE TABLE IF NOT EXISTS reflow_session_traces (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    event_key CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    user_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    thread_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    trace_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind VARCHAR(16) NOT NULL,
    started_ms BIGINT NOT NULL,
    finished_ms BIGINT,
    status VARCHAR(16) NOT NULL,
    request_json JSON NOT NULL,
    result_json JSON,
    INDEX trace_owner_thread (user_key, thread_key, id),
    INDEX trace_thread (thread_key),
    INDEX trace_expiry (started_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
