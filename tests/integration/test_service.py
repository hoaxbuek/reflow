import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.features.review.service import Service, SessionConflict
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.domain.review import Decision, Match, PlayerPerformance, Review
from lol_agent.security.identity import thread_key


def test_minute_gold_question_uses_match_when_role_is_known(tmp_path):
    match = Match(
        match_id="browser-gold", server="HN1", patch="16.22", player_position="MIDDLE",
        frames=[{"minute": 15, "player_gold": 4750, "opponent_gold": 5160, "timestamp_ms": 900000}],
    )
    service = Service(Settings(tmp_path))
    result = service.run("alice", "timeline", Review(question="15 分钟差多少经济？", match=match))
    assert result["evidence"][0]["tool"] == "lane_gold"
    assert result["evidence"][0]["gold_delta"] == -410


def test_busy_session_rejects_overlap_without_blocking_previous_lock_bucket(tmp_path):
    service = Service(Settings(tmp_path))
    first = "running"
    bucket = int(thread_key("a", first)[:2], 16) % 64
    other = next(f"other-{i}" for i in range(10000)
                 if int(thread_key("a", f"other-{i}")[:2], 16) % 64 == bucket)
    entered, release = Event(), Event()
    review = Review(question="15 分钟经济差？", plan=["lane_gold"])

    def load_match():
        entered.set()
        assert release.wait(5)
        return Match(match_id="concurrent", server="HN1", patch="16.22", frames=[])

    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(service.run, "a", first, review, default_match=load_match)
        try:
            assert entered.wait(3)
            with pytest.raises(SessionConflict, match="正在处理"):
                service.run("a", first, review)
            separate = pool.submit(service.run, "a", other, review)
            assert separate.result(timeout=3)["steps"] == 1
        finally:
            release.set()
        assert running.result(timeout=3)["steps"] == 1
    assert service.run("a", first, review)["steps"] == 1


def test_failed_plan_allows_retry_after_restart_without_losing_approval(tmp_path, monkeypatch):
    cfg = Settings(tmp_path)
    svc = Service(cfg)
    req = Review(question="经济差", review_plan=True)
    from lol_agent.features.review import nodes as review_nodes

    real_topic = review_nodes.infer_topic
    attempts = 0

    def flaky_topic(question):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("临时读取失败")
        return real_topic(question)

    monkeypatch.setattr(review_nodes, "infer_topic", flaky_topic)
    with pytest.raises(TimeoutError):
        svc.run("alice", "retry", req)

    restarted = Service(cfg)
    with pytest.raises(SessionConflict, match="没有等待"):
        restarted.run("alice", "retry", Decision(approve=True, approval_id="stale"))
    pending = restarted.run("alice", "retry", req)["pending"]
    assert pending[0]["kind"] == "review_plan"
    with pytest.raises(SessionConflict, match="待完成"):
        restarted.run("alice", "retry", Review(question="新问题"))
    result = restarted.run("alice", "retry", Decision(approve=True, approval_id=pending[0]["approval_id"]))
    assert result["answer"] and not result["pending"]


def test_restart_edit_approve_and_forget(tmp_path):
    cfg = Settings(tmp_path)
    user = "alice"
    svc = Service(cfg)
    req = Review(question="经济差", review_plan=True)
    pending_plan = svc.run(user, "s", req)["pending"][0]
    assert pending_plan["kind"] == "review_plan"
    approve_plan = Decision(approve=True, plan=["search_notes"], approval_id=pending_plan["approval_id"])
    with pytest.raises(SessionConflict):
        svc.run("bob", "s", approve_plan)
    with pytest.raises(SessionConflict):
        svc.run(user, "s", req)
    result = Service(cfg).run(user, "s", approve_plan)
    assert not result["pending"] and result["evidence"]
    with pytest.raises(SessionConflict, match="没有等待"):
        Service(cfg).run(user, "s", approve_plan)
    svc.forget_session(user, "s")
    assert svc.session_trace(user, "s")["entries"] == []


def test_decline_and_expire(tmp_path):
    svc = Service(Settings(tmp_path))
    req = Review(question="对局", review_plan=True)
    pending = svc.run("a", "s", req)["pending"][0]
    end = svc.run("a", "s", Decision(approve=False, approval_id=pending["approval_id"]))
    assert end["steps"] == 0 and "取消" in end["answer"]
    pending = svc.run("a", "s", req)["pending"][0]
    with closing(sqlite3.connect(svc.memory.path)) as db, db:
        db.execute("UPDATE sessions SET touched=0")
    svc.memory.prune(30)
    with pytest.raises(SessionConflict):
        svc.run("a", "s", Decision(approve=True, approval_id=pending["approval_id"]))


def test_authenticated_http(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_API_TOKENS", '{"a":"test-token-a","b":"test-token-b"}')
    with TestClient(create_app(Settings(tmp_path))) as client:
        assert client.get("/health").status_code == 200
        page = client.get("/")
        assert page.status_code == 200
        assert "赛后复盘工作台" in page.text
        url = "/sessions/demo/review"
        payload = {"question": "15 分钟经济差", "review_plan": True}
        assert client.post(url, json=payload).status_code == 401
        response = client.post(url, headers={"Authorization":"Bearer test-token-a"}, json=payload)
        pending = response.json()["pending"][0]
        assert pending["kind"] == "review_plan"
        missing = client.post("/sessions/demo/resume", headers={"Authorization":"Bearer test-token-a"},
                              json={"approve":True})
        assert missing.status_code == 422
        response = client.post("/sessions/demo/resume", headers={"Authorization":"Bearer test-token-b"},
                               json={"approve":True, "approval_id":pending["approval_id"]})
        assert response.status_code == 409


def test_client_history_http(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_API_TOKENS", '{"a":"test-token-a"}')
    headers = {"Authorization": "Bearer test-token-a"}

    class FakeClient:
        def account(self):
            return "private-puuid"

        def history(self, limit, *, puuid=None):
            assert limit == 10
            assert puuid == "private-puuid"
            return [{"game_id": 42, "champion_id": 222, "win": True,
                     "kills": 8, "deaths": 2, "assists": 11}]

    class FakeConnection:
        def __enter__(self):
            return FakeClient()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("lol_agent.app.api.connect", lambda lockfile=None: FakeConnection())

    def fake_load(settings, user, lockfile=None, opponent_id=None, game_id=None):
        assert user == "a"
        assert opponent_id == 7
        assert game_id == "42"
        return Match(match_id="42", server="HN1", patch="16.22", frames=[],
                     player_champion_id=222, opponent_champion_id=157)

    monkeypatch.setattr("lol_agent.app.api.load_review_match", fake_load)
    with TestClient(create_app(Settings(tmp_path))) as client:
        assert client.get("/client/matches").status_code == 401
        assert client.get("/client/status", headers=headers).json() == {"connected": True, "source": "lcu"}
        response = client.get("/client/matches?limit=10", headers=headers)
        assert response.status_code == 200
        assert response.json()["count"] == 1
        assert response.json()["matches"][0]["champion_id"] == 222
        assert "private-puuid" not in response.text
        assert client.get("/client/matches?limit=21", headers=headers).status_code == 422
        detail = client.get("/client/matches/42?opponent_id=7", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["player_champion_id"] == 222
        assert detail.json()["opponent_champion_id"] == 157

    class MissingConnection:
        def __enter__(self):
            raise ClientError("等待客户端")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("lol_agent.app.api.connect", lambda lockfile=None: MissingConnection())
    with TestClient(create_app(Settings(tmp_path))) as client:
        response = client.get("/client/matches", headers=headers)
        assert response.status_code == 503
        assert response.json()["detail"] == "等待客户端"


def test_settings_load_lockfile(tmp_path, monkeypatch):
    lockfile = tmp_path / "LeagueClient" / "lockfile"
    monkeypatch.setenv("LOL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOL_LOCKFILE", str(lockfile))
    assert Settings.load().lockfile == lockfile


def test_role_rag_uses_position_named_in_question_when_client_lacks_lane(tmp_path):
    match = Match(
        match_id="QUESTION-MID", server="HN1", patch="general", player_position=None,
        frames=[{"minute": 10, "player_gold": 6000, "timestamp_ms": 600_000}],
        player_performance=PlayerPerformance(gold_earned=10_000, damage_to_champions=18_000),
    )
    result = Service(Settings(tmp_path)).run(
        "a", "question-mid", Review(question="这局中单经济和伤害该怎么提升？", match=match),
    )

    evidence = result["evidence"][0]
    assert evidence["tool"] == "search_notes"
    assert evidence["retrieval"]["position"] == "MIDDLE"
    assert evidence["retrieval"]["position_source"] == "question"
    assert evidence["context"]["position"] == "MIDDLE"
    assert evidence["context"]["position_source"] == "question"
    assert not any(hit["id"].startswith(("role/top/", "role/jungle/")) for hit in evidence["hits"])
    assert any(hit["id"].startswith("role/mid/") for hit in evidence["hits"])
    assert "本局中单赛后数据" in result["answer"]
    assert "本局经济 10000" in result["answer"]


def test_role_rag_fuses_match_metrics_and_knowledge(tmp_path):
    match = Match(
        match_id="SUPPORT-RAG", server="HN1", patch="general", frames=[],
        player_position="UTILITY", opponent_position="UTILITY",
        player_performance=PlayerPerformance(
            vision_score=84, wards_placed=33, wards_killed=9, time_ccing_others=37),
        opponent_performance=PlayerPerformance(
            vision_score=56, wards_placed=30, wards_killed=6, time_ccing_others=62),
    )
    result = Service(Settings(tmp_path)).run(
        "a", "role-fusion",
        Review(question="这局辅助视野和控制该怎么提升？", match=match),
    )
    assert result["steps"] == 1
    evidence = result["evidence"][0]
    assert evidence["tool"] == "search_notes"
    assert evidence["context"]["position"] == "UTILITY"
    assert evidence["context"]["focus"]["key"] == "time_ccing_others"
    assert evidence["focus_hits"][0]["id"] == "role/utility/control"
    assert "本局辅助赛后数据" in result["answer"]
    assert "视野得分 84" in result["answer"]
    assert "训练建议：优先复盘控制时长" in result["answer"]
    assert "role/utility/" in result["answer"]
    assert "SUPPORT-RAG@role-performance" in result["answer"]


@pytest.mark.parametrize(("timestamp", "expected_per_minute"), [(None, None), (900_000, 800)])
def test_role_rag_with_optional_frame_timestamp(tmp_path, timestamp, expected_per_minute):
    match = Match(
        match_id="ADC-RAG", server="HN1", patch="general", player_position="BOTTOM",
        frames=[{"minute": 15, "player_gold": 4_750, "timestamp_ms": timestamp}],
        player_performance=PlayerPerformance(gold_earned=4_750, damage_to_champions=12_000),
    )
    result = Service(Settings(tmp_path)).run(
        "a", "role-rag", Review(question="这局射手伤害怎么提升？", match=match),
    )
    evidence = result["evidence"][0]
    metrics = {metric["key"]: metric["player"] for metric in evidence["context"]["metrics"]}
    assert evidence["status"] == "ok"
    assert metrics["damage_to_champions"] == 12_000
    assert metrics["damage_per_minute"] == expected_per_minute
    assert "ADC-RAG@role-performance" in result["answer"]
