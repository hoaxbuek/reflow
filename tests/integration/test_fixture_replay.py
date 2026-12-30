from fastapi.testclient import TestClient

from evals.fixture_replay import FIXTURE_DIR, fixture_connects, run_replay
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.fixture_client import FixtureLeagueClient
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.data_sources.cn.timeline import sync_recent
from lol_agent.security.identity import user_key

import pytest

ACCOUNT = "reflow-fixture-puuid-0001"


def test_fixture_client_implements_lcu_contract_deterministically():
    client = FixtureLeagueClient(FIXTURE_DIR)
    assert client.account() == ACCOUNT
    document = client.get("/lol-summoner/v1/current-summoner")
    assert document["puuid"] == ACCOUNT
    document["puuid"] = "mutated"
    assert client.account() == ACCOUNT

    rows = client.history(20)
    assert [row["game_id"] for row in rows] == [900003, 900002, 900001]
    assert [(row["champion_id"], row["win"]) for row in rows] == [(157, True), (103, False), (103, True)]
    assert rows[0]["started_at"] == "2026-11-12T12:00:00.000Z"
    assert [row["game_id"] for row in client.history(2)] == [900003, 900002]

    game, player, frames = client.timeline(900003)
    assert game["gameId"] == 900003 and player["participantId"] == 3
    assert [frame["timestamp"] for frame in frames] == sorted(frame["timestamp"] for frame in frames)
    assert len(frames) == 21
    match = client.match(900003, None, allow_solo=True)
    assert match.lane_gold(15) == -450
    assert match.player_champion_id == 157 and match.opponent_champion_id == 103
    assert len(match.player_deaths()) == 6
    assert client.latest_match().match_id == "900003"

    with pytest.raises(ClientError):
        client.get("/lol-match-history/v1/unknown")
    with pytest.raises(ClientError):
        client.get("/lol-match-history/v1/games/123")
    with pytest.raises(ClientError):
        client.get("/lol-match-history/v1/products/lol/another-puuid/matches")


def test_fixture_replay_runs_sync_cache_and_single_match_review(tmp_path):
    summary = run_replay(FIXTURE_DIR, data_dir=tmp_path, user="fixture-user")

    assert summary["synced"] == 3
    assert summary["history_count"] == 3
    assert summary["cached_match_ids"] == ["900001", "900002", "900003"]
    owner = user_key(f"fixture-user\0{ACCOUNT}")
    with timeline_cache.archive(tmp_path) as db:
        assert {int(row["game_id"]) for row in timeline_cache.read_history(db, owner)} == {
            900001, 900002, 900003}
        metadata, frames = timeline_cache.read_timeline(db, owner, "900003")
        assert metadata["player_id"] == 3 and len(frames) == 21
        assert timeline_cache.owners_for_user(db, "fixture-user") == [owner]

    review = summary["review"]
    assert review["match_id"] == "900003"
    assert "-450" in review["answer"] and "[900003@15m]" in review["answer"]
    assert [citation["id"] for citation in review["citations"]] == ["900003@15m"]

    followup = summary["followup"]
    assert "-250" in followup["answer"] and "[900003@10m]" in followup["answer"]
    assert [citation["id"] for citation in followup["citations"]] == ["900003@10m"]
    assert summary["trace_statuses"] == ["completed", "completed"]


def test_fixture_replay_serves_http_pipeline_without_league_client(tmp_path):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"fixture":"fixture-token"}',
        "LOL_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
    })
    headers = {"Authorization": "Bearer fixture-token"}
    client = FixtureLeagueClient(FIXTURE_DIR)

    with TestClient(create_app(settings)) as http, fixture_connects(client):
        assert http.get("/client/status", headers=headers).json() == {"connected": True, "source": "lcu"}
        recent = http.get("/client/matches?limit=20", headers=headers)
        assert recent.status_code == 200
        assert [row["game_id"] for row in recent.json()["matches"]] == [900003, 900002, 900001]
        assert sync_recent(settings, "fixture") == 3

        detail = http.get("/client/matches/900003", headers=headers)
        assert detail.status_code == 200, detail.text
        match = detail.json()
        assert match["match_id"] == "900003"
        frame = next(item for item in match["frames"] if item["minute"] == 15)
        assert (frame["player_gold"], frame["opponent_gold"]) == (6000, 6450)
        assert (match["player_champion_id"], match["opponent_champion_id"]) == (157, 103)

        reviewed = http.post("/sessions/web-900003/review", headers=headers, json={
            "match": match, "question": "15 分钟我落后多少？", "plan": ["lane_gold"],
        })
        assert reviewed.status_code == 200, reviewed.text
        assert "-450" in reviewed.json()["answer"]
        assert [citation["id"] for citation in reviewed.json()["citations"]] == ["900003@15m"]

        for removed in (
            "/trends", "/training/goal", "/training/cs-goal", "/compare", "/reports/weekly",
            "/memory/profile", "/harness/suites", "/client/live", "/shares/not-a-token",
            "/matches/900003/highlights",
        ):
            assert http.get(removed, headers=headers).status_code == 404, removed
