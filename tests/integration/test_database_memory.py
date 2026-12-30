import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from dotenv import dotenv_values

from lol_agent.features.review.service import Service
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Decision, Review
from lol_agent.memory.backend import build_memory
from lol_agent.memory.import_sqlite import import_sqlite_memory
from lol_agent.security.identity import thread_key, user_key


@pytest.fixture
def database_memory_settings(tmp_path):
    env_file = os.environ.get("LOL_TEST_DATABASE_MEMORY_ENV")
    if not env_file:
        pytest.skip("需要配置 MySQL 和 Redis 集成测试数据库")
    settings = Settings.from_env({**dotenv_values(env_file), "LOL_DATA_DIR": str(tmp_path / "current"),
                                  "LOL_MODEL": "", "LOL_EMBEDDING_MODEL": ""})
    assert settings.memory_backend == "mysql-redis"
    return settings


def test_mysql_redis_reuses_connections_and_rolls_back_failed_transactions(database_memory_settings):
    with closing(build_memory(database_memory_settings)) as memory:
        lock_name = uuid4().hex
        with memory.transaction() as cursor:
            cursor.execute("SELECT CONNECTION_ID()")
            pooled_id = cursor.fetchone()[0]
        with memory.lock_session(lock_name):
            with memory.transaction() as cursor:
                cursor.execute("SELECT CONNECTION_ID()")
                assert cursor.fetchone()[0] == pooled_id

        key = user_key(f"db-test-{uuid4().hex}")
        try:
            with pytest.raises(ValueError, match="test rollback"):
                with memory.transaction() as cursor:
                    cursor.execute(
                        "INSERT INTO reflow_memory_approvals(operation,user_key,action,approved,recorded_at) "
                        "VALUES(%s,%s,'review_plan',1,UTC_TIMESTAMP(6))",
                        (f"rollback-{key}", key),
                    )
                    raise ValueError("test rollback")
            with memory.transaction() as cursor:
                cursor.execute("SELECT COUNT(*) FROM reflow_memory_approvals WHERE operation=%s", (f"rollback-{key}",))
                assert cursor.fetchone()[0] == 0
        finally:
            with memory.transaction() as cursor:
                cursor.execute("DELETE FROM reflow_memory_approvals WHERE user_key=%s", (key,))

        with memory.saver() as before:
            pass
        with memory.saver() as after:
            assert after is before


def test_mysql_redis_allows_concurrent_trace_writes(database_memory_settings):
    users = [f"db-test-{uuid4().hex}" for _ in range(8)]
    session = "concurrent-trace"
    keys = [thread_key(user, session) for user in users]
    barrier = Barrier(len(users))
    with closing(build_memory(database_memory_settings)) as memory:
        def record(user, key):
            with memory.lock_session(key):
                barrier.wait(timeout=15)
                owner = user_key(user)
                trace = uuid4().hex
                entry = memory.traces.start(owner, key, trace, "review", {})
                memory.traces.finish(entry, "completed", {})
                page = memory.traces.page(owner, key, 30, limit=5, before=None, trace_id=None)
                assert [(row["trace_id"], row["status"]) for row in page["entries"]] == [(trace, "completed")]

        try:
            with ThreadPoolExecutor(max_workers=len(users)) as workers:
                list(workers.map(record, users, keys))
        finally:
            for key in keys:
                memory.forget_session(key)


def test_mysql_redis_migrates_pending_review_and_approvals(tmp_path, database_memory_settings):
    settings = database_memory_settings
    legacy = Service(Settings(tmp_path / "legacy"))
    user = f"db-test-{uuid4().hex}"
    key = user_key(user)
    session = "review"
    match = load_match(Path(__file__).parents[2] / "examples" / "cn-match.json")
    legacy.memory.decide(key, f"{user}:old", "review_plan", True)
    pending = legacy.run(user, session, Review(question="15 分钟经济差多少？", minute=15, match=match,
                                              plan=["lane_gold"], review_plan=True))["pending"][0]
    live = Service(settings)
    try:
        assert import_sqlite_memory(settings, legacy.settings.data_dir) == {
            "facts": 0, "approvals": 1, "sessions": 1, "traces": 1,
        }
        assert import_sqlite_memory(settings, legacy.settings.data_dir) == {
            "facts": 0, "approvals": 0, "sessions": 0, "traces": 0,
        }

        result = live.run(user, session, Decision(approve=True, approval_id=pending["approval_id"]))
        assert not result["pending"]
        restarted = Service(settings)
        trace = restarted.session_trace(user, session, trace_id=result["trace_id"])["entries"]
        assert [(row["kind"], row["status"]) for row in trace] == [("resume", "completed"), ("review", "paused")]
        paused_note = trace[-1]["result"]["task_note"]
        assert paused_note["task_state"]["status"] == "waiting_approval"
        assert paused_note["blocker"][0]["code"] == "approval_required"
        assert paused_note["action"] == [{"kind": "review_plan", "approval_id": pending["approval_id"]}]
        note = trace[0]["result"]["task_note"]
        assert note["task_state"]["status"] == "completed" and note["action"] == []
        assert any(item.get("source") == "DEMO-CN-001@15m" for item in note["conclusion"])
        question = Review(question="那 10 分钟呢？", minute=10, plan=["lane_gold"])
        followup = restarted.run(user, session, question)
        assert "DEMO-CN-001@10m" in followup["answer"]

        with restarted.memory.saver() as saver:
            config = {"configurable": {"thread_id": thread_key(user, session)}}
            values = saver.get_tuple(config).checkpoint["channel_values"]
            assert len(values["history"]) == 2 and values["previous_task_note"] == note
            other = {"configurable": {"thread_id": thread_key(user + "-other", session)}}
            assert saver.get_tuple(other) is None
        restarted.forget_session(user, session)
        with restarted.memory.saver() as saver:
            assert saver.get_tuple(config) is None
        assert restarted.session_trace(user, session)["entries"] == []
    finally:
        live.forget_session(user, session)
        with live.memory.transaction() as cursor:
            cursor.execute("DELETE FROM reflow_memory_approvals WHERE user_key=%s", (key,))
