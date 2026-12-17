import json
import logging
import os
import subprocess
import sys
from unittest.mock import Mock
import sqlite3
from contextlib import closing

import httpx
import pytest

from lol_agent.features.review.service import Service, SessionConflict
from lol_agent.config.settings import Settings
from lol_agent.domain.review import Decision, Review
from lol_agent.data_sources.cn.local import load_match
from pathlib import Path
from langchain_core.messages import AIMessage
from fastapi.testclient import TestClient
from lol_agent.app.api import create_app
from lol_agent.features.review.graph import build
from lol_agent.security.identity import thread_key, user_key


def events(caplog, trace):
    entries = [json.loads(record.message) for record in caplog.records if record.name == "lol_agent"]
    return [entry for entry in entries if entry.get("trace_id") == trace]


def checkpoint(svc, user="player", session="test"):
    with svc.memory.saver() as saver:
        graph = build(svc.memory, saver, svc.notes, None, None, svc.settings)
        return graph.get_state({"configurable": {"thread_id": thread_key(user, session)}})


@pytest.mark.parametrize("recovers", [True, False])
def test_read_timeout(tmp_path, caplog, recovers):
    caplog.set_level(logging.INFO, logger="lol_agent")
    svc = Service(Settings(tmp_path))
    # Inject failure at the outbound embedding boundary, keeping the actual tool and graph.
    svc.embeddings = Mock()
    failure = httpx.ReadTimeout("hidden diagnostic")
    svc.embeddings.embed_query.side_effect = [failure, [1.0] if recovers else failure]
    svc.embeddings.embed_documents.side_effect = lambda docs: [[1.0] for _ in docs]
    result = svc.run("player", "test", Review(question="经济差", plan=["search_notes"]))
    assert svc.embeddings.embed_query.call_count == 2
    evidence = result["evidence"][0]
    assert evidence["status"] == ("ok" if recovers else "failed")
    assert ("超时" not in result["answer"]) if recovers else ("重试后仍未取得" in result["answer"])
    assert checkpoint(svc).values["evidence"] == result["evidence"]
    assert svc.memory.goal(user_key("player")) is None
    log = events(caplog, result["trace_id"])
    assert sum(e["event"] == "tool_retry" for e in log) == 1
    assert log[-1]["event"] == "request" and log[-1]["failures"] == int(not recovers)


@pytest.mark.parametrize("args", [{"minute": -1}, {"minute": 10, "extra": "sensitive-string"}])
def test_invalid_arguments(tmp_path, caplog, args):
    caplog.set_level(logging.INFO, logger="lol_agent")
    svc = Service(Settings(tmp_path))
    svc.chat = Mock()
    svc.chat.bind_tools.return_value.invoke.return_value = AIMessage(content="", tool_calls=[
        {"id": "bad", "name": "lane_gold", "args": args}])
    svc.chat.with_structured_output.return_value.invoke.side_effect = RuntimeError("offline")
    match = load_match(Path(__file__).resolve().parents[2] / "examples/cn-match.json")
    result = svc.run("player", "test", Review(question="15 分钟", match=match, plan=["lane_gold"]))
    assert "-410" in result["answer"]
    saved = checkpoint(svc).values
    assert saved["call"]["args"] == {"minute": 15}
    assert saved["evidence"] == result["evidence"]
    log = events(caplog, result["trace_id"])
    assert any(e["event"] == "tool_call_rejected" for e in log)
    assert log[-1]["failures"] == 0
    assert "sensitive-string" not in caplog.text


def test_duplicate_approval(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="lol_agent")
    svc = Service(Settings(tmp_path))
    first = svc.run("player", "test", Review(question="经济差", plan=["search_notes"], review_plan=True,
                                             training_goal="练习补刀"))
    plan = Decision(approve=True, approval_id=first["pending"][0]["approval_id"])
    second = svc.run("player", "test", plan)
    with pytest.raises(SessionConflict, match="已过期"):
        svc.run("player", "test", plan)
    assert svc.memory.goal(user_key("player")) is None
    goal = Decision(approve=True, approval_id=second["pending"][0]["approval_id"])
    final = svc.run("player", "test", goal)
    assert "已保存" in final["answer"]
    with pytest.raises(SessionConflict, match="没有等待"):
        svc.run("player", "test", goal)
    with closing(sqlite3.connect(svc.memory.path)) as db:
        operations = db.execute("SELECT operation FROM approvals ORDER BY operation").fetchall()
        assert operations == [(first["trace_id"] + ":goal",), (first["trace_id"] + ":plan",)]
        assert db.execute("SELECT value FROM facts").fetchall() == [("练习补刀",)]
    reasons = [e["reason"] for e in events(caplog, first["trace_id"]) if e["event"] == "request_rejected"]
    assert reasons == ["approval_mismatch", "nothing_pending"]


def test_resume_in_fresh_process(tmp_path):
    env = {**os.environ, "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "", "LOL_EMBEDDING_MODEL": "",
           "LOL_MEMORY_BACKEND": "sqlite", "PYTHONIOENCODING": "utf-8"}
    def cli(*args):
        proc = subprocess.run([sys.executable, "-m", "lol_agent.app.cli", "--user", "player",
                               "--session", "test", *args], env=env, capture_output=True,
                              encoding="utf-8", check=True, timeout=30)
        logs = [json.loads(line) for line in proc.stderr.splitlines() if line.startswith("{")]
        return json.loads(proc.stdout), logs

    before, first_logs = cli("review", "经济差", "--focus", "notes", "--goal", "检查回城")
    svc = Service(Settings(tmp_path))
    assert checkpoint(svc).interrupts and svc.memory.goal(user_key("player")) is None
    after, next_logs = cli("resume", "approve", "--approval-id", before["pending"][0]["approval_id"])
    assert not after["pending"] and "训练目标已保存" in after["answer"]
    assert after["evidence"] == before["evidence"] and svc.memory.goal(user_key("player")) == "检查回城"
    assert not checkpoint(svc).next
    trace = before["trace_id"]
    assert after["trace_id"] == trace
    assert any(e.get("trace_id") == trace and e.get("paused") is True for e in first_logs)
    assert any(e.get("trace_id") == trace and e["event"] == "resume" for e in next_logs)
    assert any(e.get("trace_id") == trace and e.get("paused") is False for e in next_logs)
    page, _ = cli("trace", "--trace-id", trace)
    assert [(row["kind"], row["status"]) for row in page["entries"]] == [("resume", "completed"), ("review", "paused")]


def test_cross_user_resume(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="lol_agent")
    monkeypatch.setenv("LOL_API_TOKENS", '{"alice":"token-a","bob":"token-b"}')
    with TestClient(create_app(Settings(tmp_path))) as http:
        alice = {"Authorization": "Bearer token-a"}
        bob = {"Authorization": "Bearer token-b"}
        review = http.post("/sessions/test/review", headers=alice, json={
            "question": "经济差", "plan": ["search_notes"], "training_goal": "练习补刀"})
        assert review.status_code == 200
        original = review.json()
        decision = {"approve": True, "approval_id": original["pending"][0]["approval_id"]}
        denied = http.post("/sessions/test/resume", headers=bob, json=decision)
        assert denied.status_code == 409 and "没有等待" in denied.json()["detail"]
        denial_trace = denied.headers["X-Trace-Id"]
        assert denial_trace != original["trace_id"]
        record = next(e for e in events(caplog, denial_trace) if e["event"] == "request_rejected")
        assert record["user"] == user_key("bob") and record["reason"] == "nothing_pending"
        svc = http.app.state.service
        assert checkpoint(svc, "alice").interrupts[0].id == decision["approval_id"]
        assert not checkpoint(svc, "bob").values
        assert svc.memory.goal(user_key("alice")) is None
        assert svc.memory.goal(user_key("bob")) is None
        accepted = http.post("/sessions/test/resume", headers=alice, json=decision)
        assert accepted.status_code == 200 and accepted.json()["trace_id"] == original["trace_id"]
        assert svc.memory.goal(user_key("alice")) == "练习补刀"
        assert svc.memory.goal(user_key("bob")) is None
