import json
from contextlib import contextmanager, nullcontext

import httpx
import pytest
from fastapi.testclient import TestClient

from evals.fixture_replay import FIXTURE_DIR
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.fixture_client import FixtureLeagueClient
from lol_agent.data_sources.cn.lcu import ClientError, LeagueClient
from lol_agent.features.live import service as live_service


def fixture_factory(live_file=None):
    client = FixtureLeagueClient(FIXTURE_DIR, live_file=live_file)
    return lambda: nullcontext(client)


@contextmanager
def offline_client():
    raise ClientError("客户端未启动")
    yield


def test_fixture_live_game_returns_phase_and_in_game_data():
    client = FixtureLeagueClient(FIXTURE_DIR)
    live = client.live_game()
    assert live["phase"] == "InProgress"
    assert live["session"]["gameData"]["queue"]["id"] == 420
    assert live["allgamedata"]["gameData"]["gameTime"] == 754.0
    live["session"]["gameData"]["queue"]["id"] = 1
    assert client.live_game()["session"]["gameData"]["queue"]["id"] == 420

    champ_select = FixtureLeagueClient(FIXTURE_DIR, live_file="live/champselect.json").live_game()
    assert champ_select == {
        "phase": "ChampSelect",
        "session": {"gameData": {"queue": {"id": 420, "name": "RANKED_SOLO_5x5"}}},
        "allgamedata": None,
    }
    idle = FixtureLeagueClient(FIXTURE_DIR, live_file="live/idle.json").live_game()
    assert idle["phase"] == "None" and idle["allgamedata"] is None


def test_league_client_live_game_reads_gameflow_and_live_data():
    requested = []
    allgamedata = {
        "activePlayer": {"summonerName": "SecretName", "championName": "Ahri",
                         "level": 4, "currentGold": 321.5},
        "allPlayers": [{"summonerName": "SecretName", "team": "ORDER", "championName": "Ahri",
                        "scores": {"kills": 1, "deaths": 0, "assists": 2, "creepScore": 30}}],
        "events": {"Events": [{"EventName": "GameStart", "EventTime": 0.0}]},
        "gameData": {"gameTime": 123.5},
    }

    def respond(request):
        requested.append(request.url.path)
        if request.url.path == "/lol-gameflow/v1/gameflow-phase":
            return httpx.Response(200, json="InProgress")
        if request.url.path == "/lol-gameflow/v1/session":
            return httpx.Response(200, json={"gameData": {"queue": {"id": 420}}})
        if request.url.path == "/liveclientdata/allgamedata":
            return httpx.Response(200, json=allgamedata)
        return httpx.Response(404)

    with httpx.Client(base_url="https://127.0.0.1", transport=httpx.MockTransport(respond)) as http:
        live = LeagueClient(http).live_game()
    assert live["phase"] == "InProgress"
    assert live["session"]["gameData"]["queue"]["id"] == 420
    assert live["allgamedata"]["gameData"]["gameTime"] == 123.5
    assert requested == ["/lol-gameflow/v1/gameflow-phase", "/lol-gameflow/v1/session",
                         "/liveclientdata/allgamedata"]

    calls = []

    def idle(request):
        calls.append(request.url.path)
        return httpx.Response(200, json="None")

    with httpx.Client(base_url="https://127.0.0.1", transport=httpx.MockTransport(idle)) as http:
        idle_state = LeagueClient(http).live_game()
    assert idle_state == {"phase": "None", "session": None, "allgamedata": None}
    assert calls == ["/lol-gameflow/v1/gameflow-phase"]


def test_collect_live_status_from_fixture_is_sanitized_stale_and_cached(tmp_path):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path)})
    now = 1_800_000_000.0
    live = live_service.collect_live_status(settings, "live-user", now=now,
                                            client_factory=fixture_factory())
    assert live["available"] is True and live["in_game"] is True
    assert live["state"] == "in_game" and live["stale"] is False
    assert live["source"] == "lcu" and live["phase"] == "InProgress"
    assert live["age_seconds"] == 0.0 and live["stale_after_seconds"] == 30
    assert live["cache_used"] is False
    assert live["queue"] == {"id": 420, "name": "单排/双排"}
    assert live["game_time_seconds"] == 754.0
    assert live["champion"] == {"name": "Ahri"}
    assert live["player"] == {"level": 11, "kills": 3, "deaths": 1, "assists": 4,
                              "cs": 132, "gold": 850, "team": "ORDER", "position": "MIDDLE"}
    assert live["team"] == {"side": "ORDER", "label": "蓝方", "kills": 11, "deaths": 6, "assists": 21}
    assert live["objectives"]["ORDER"] == {"dragons": 1, "barons": 0, "heralds": 1,
                                           "turrets": 1, "inhibitors": 0, "aces": 1}
    assert live["objectives"]["CHAOS"] == {"dragons": 1, "barons": 0, "heralds": 0,
                                           "turrets": 1, "inhibitors": 0, "aces": 0}
    assert {event["type"] for event in live["objectives"]["events"]} == {
        "herald", "dragon", "turret", "ace"}
    dragon = next(event for event in live["objectives"]["events"] if event["type"] == "dragon")
    assert dragon == {"type": "dragon", "team": "ORDER", "time_seconds": 372.0,
                      "subtype": "Fire", "stolen": False}
    serialized = json.dumps(live, ensure_ascii=False)
    for sensitive in ("ReflowFixture", "TopMain", "EnemyMid", "JungleMain", "summonerName", "puuid"):
        assert sensitive not in serialized
    cache_files = list(tmp_path.glob("live-status-*.json"))
    assert len(cache_files) == 1
    assert "ReflowFixture" not in cache_files[0].read_text("utf-8")

    champ_select = live_service.collect_live_status(
        settings, "live-user", now=now + 5, client_factory=fixture_factory("live/champselect.json"))
    assert champ_select["available"] is False and champ_select["in_game"] is False
    assert champ_select["state"] == "not_in_game" and champ_select["phase"] == "ChampSelect"
    assert "ChampSelect" in champ_select["message"]
    assert champ_select["cache_used"] is True and champ_select["stale"] is False
    assert champ_select["age_seconds"] == 5.0
    assert champ_select["last_game"]["player"]["kills"] == 3
    assert champ_select["last_game"]["stale"] is False

    idle_stale = live_service.collect_live_status(
        settings, "live-user", now=now + 45, client_factory=fixture_factory("live/idle.json"))
    assert idle_stale["state"] == "not_in_game" and idle_stale["phase"] == "None"
    assert idle_stale["cache_used"] is True and idle_stale["stale"] is True
    assert idle_stale["age_seconds"] == 45.0
    assert idle_stale["last_game"]["stale"] is True

    offline = live_service.collect_live_status(
        settings, "live-user", now=now + 45, client_factory=offline_client)
    assert offline["available"] is False and offline["in_game"] is False
    assert offline["state"] == "offline" and offline["cache_used"] is True
    assert offline["stale"] is True and offline["age_seconds"] == 45.0
    assert offline["last_game"]["champion"] == {"name": "Ahri"}
    assert offline["last_game"]["player"]["kills"] == 3
    assert "未连接" in offline["message"]

    other_user = live_service.collect_live_status(
        settings, "other-user", now=now + 45, client_factory=offline_client)
    assert other_user["state"] == "offline" and other_user["available"] is False
    assert other_user["cache_used"] is False and other_user["last_game"] is None
    assert other_user["stale"] is False and other_user["age_seconds"] is None


def test_live_status_handles_incomplete_and_unexpected_client_data(tmp_path):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path / "live")})
    incomplete = live_service.collect_live_status(
        settings, "live-user", now=1_800_000_000.0,
        client_factory=fixture_factory("live/ingame-incomplete.json"))
    assert incomplete["available"] is False and incomplete["in_game"] is False
    assert incomplete["state"] == "unavailable" and incomplete["phase"] == "InProgress"
    assert "不完整" in incomplete["message"]

    class WeirdClient:
        def live_game(self):
            return "not-a-dict"

    weird = live_service.collect_live_status(
        settings, "live-user", now=1_800_000_000.0,
        client_factory=lambda: nullcontext(WeirdClient()))
    assert weird["state"] == "unavailable" and weird["available"] is False

    class BoomClient:
        def live_game(self):
            raise RuntimeError("boom")

    boom = live_service.collect_live_status(
        settings, "live-user", now=1_800_000_000.0,
        client_factory=lambda: nullcontext(BoomClient()))
    assert boom["state"] == "offline" and boom["available"] is False
    assert "不可用" in boom["message"]


def test_client_live_endpoint_uses_fixture_and_degrades_without_client(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"live":"live-token"}',
        "LOL_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
    })
    headers = {"Authorization": "Bearer live-token"}
    monkeypatch.setattr(live_service, "connect", lambda _lockfile=None: nullcontext(FixtureLeagueClient(FIXTURE_DIR)))

    with TestClient(create_app(settings)) as http:
        assert http.get("/client/live").status_code == 401
        response = http.get("/client/live", headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["available"] is True and body["in_game"] is True
        assert body["state"] == "in_game" and body["stale"] is False
        assert body["queue"]["name"] == "单排/双排"
        assert body["player"]["kills"] == 3 and body["player"]["cs"] == 132
        assert body["objectives"]["ORDER"]["dragons"] == 1
        assert "ReflowFixture" not in response.text and "summonerName" not in response.text

        monkeypatch.setattr(live_service, "connect", lambda _lockfile=None: offline_client())
        offline = http.get("/client/live", headers=headers)
        assert offline.status_code == 200, offline.text
        offline_body = offline.json()
        assert offline_body["available"] is False and offline_body["in_game"] is False
        assert offline_body["state"] == "offline" and offline_body["cache_used"] is True
        assert offline_body["last_game"]["player"]["kills"] == 3
        assert "ReflowFixture" not in offline.text

        monkeypatch.setattr(live_service, "connect",
                            lambda _lockfile=None: nullcontext(
                                FixtureLeagueClient(FIXTURE_DIR, live_file="live/champselect.json")))
        champ_select = http.get("/client/live", headers=headers)
        assert champ_select.status_code == 200
        assert champ_select.json()["state"] == "not_in_game"
        assert champ_select.json()["phase"] == "ChampSelect"
        assert champ_select.json()["available"] is False

        monkeypatch.setattr(live_service, "connect", lambda _lockfile=None: nullcontext(
            FixtureLeagueClient(FIXTURE_DIR, live_file="live/ingame-incomplete.json")))
        incomplete = http.get("/client/live", headers=headers)
        assert incomplete.status_code == 200
        assert incomplete.json()["state"] == "unavailable"
