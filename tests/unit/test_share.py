import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lol_agent.app import share_api
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.security.identity import user_key
from lol_agent.security.share import ShareError, issue_share, read_share


def settings(secret="test-secret"):
    return SimpleNamespace(auth=SimpleNamespace(jwt_secret=secret))


def test_share_token_round_trip():
    config = settings()
    issued = issue_share(config, "player-one", "123456789", now=1_800_000_000)
    assert issued["expires_at"] == 1_800_000_000 + 7 * 24 * 3600
    payload = read_share(config, issued["token"], now=1_800_000_001)
    assert payload == {"v": 1, "sub": "player-one", "game_id": "123456789",
                       "exp": issued["expires_at"]}
    assert "." not in issued["token"].replace(".", "", 1)


def test_share_token_expires():
    config = settings()
    issued = issue_share(config, "player-one", "1", ttl_seconds=60, now=1_800_000_000)
    with pytest.raises(ShareError) as error:
        read_share(config, issued["token"], now=1_800_000_060)
    assert error.value.status == 410


def test_share_token_rejects_tampering():
    config = settings()
    issued = issue_share(config, "player-one", "1", now=1_800_000_000)
    encoded, signature = issued["token"].split(".", 1)
    with pytest.raises(ShareError) as error:
        read_share(config, f"{encoded}.{signature[:-2]}AA", now=1_800_000_001)
    assert error.value.status == 403
    with pytest.raises(ShareError) as error:
        read_share(config, "not-a-token", now=1_800_000_001)
    assert error.value.status == 403


def test_share_token_rejects_other_secret():
    issued = issue_share(settings("secret-a"), "player-one", "1", now=1_800_000_000)
    with pytest.raises(ShareError) as error:
        read_share(settings("secret-b"), issued["token"], now=1_800_000_001)
    assert error.value.status == 403


def test_share_requires_configured_secret():
    with pytest.raises(ShareError) as error:
        issue_share(settings(""), "player-one", "1")
    assert error.value.status == 503
    issued = issue_share(settings("secret-a"), "player-one", "1", now=1_800_000_000)
    with pytest.raises(ShareError) as error:
        read_share(settings(""), issued["token"])
    assert error.value.status == 503


def test_share_rejects_bad_game_id():
    with pytest.raises(ShareError) as error:
        issue_share(settings(), "player-one", "abc")
    assert error.value.status == 400


def test_share_default_clock_is_now(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1_900_000_000)
    issued = issue_share(settings(), "player-one", "5")
    assert issued["expires_at"] == 1_900_000_000 + 7 * 24 * 3600
    assert read_share(settings(), issued["token"])["game_id"] == "5"


def test_share_api_creates_and_reads_a_match(tmp_path, monkeypatch):
    config = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"sharer":"share-token"}',
        "LOL_JWT_SECRET": "api-test-secret",
    })
    class Client:
        def account(self):
            return "acc-1"

    @contextmanager
    def fake_connect(_):
        yield Client()

    metadata = {
        "game_id": "424242",
        "player_id": 1,
        "platformId": "HN1",
        "gameVersion": "16.22",
        "participants": [
            {"participantId": 1, "teamId": 100, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "teamPosition": "MIDDLE"},
        ],
    }
    frames = [{
        "timestamp": 60000,
        "participantFrames": {
            "1": {"totalGold": 500, "minionsKilled": 8},
            "6": {"totalGold": 520, "minionsKilled": 9},
        },
        "events": [],
    }]
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.save_timeline(db, user_key("sharer\0acc-1"), metadata, frames)

    monkeypatch.setattr(share_api, "connect", fake_connect)

    def fail_live_load(*args, **kwargs):
        raise AssertionError("带缓存归属的分享链接不应再连接客户端")

    monkeypatch.setattr(share_api, "load_review_match", fail_live_load)
    headers = {"Authorization": "Bearer share-token"}
    with TestClient(create_app(config)) as client:
        assert client.post("/shares", json={"game_id": "1"}).status_code == 401
        created = client.post("/shares", headers=headers, json={"game_id": "424242"})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["path"] == f"/shares/{body['token']}"
        assert body["expires_at"] > time.time()

        read = client.get(body["path"])
        assert read.status_code == 200, read.text
        payload = read.json()
        assert payload["match_id"] == "424242"
        assert payload["read_only"] is True and payload["shared_by"] == "sharer"

        missing = client.post("/shares", headers=headers, json={"game_id": "999"})
        assert client.get(missing.json()["path"]).status_code == 404
        assert client.get("/shares/broken").status_code == 403
        assert client.post("/shares", headers=headers, json={"game_id": "abc"}).status_code == 422


def test_share_api_reports_missing_secret(tmp_path):
    config = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"sharer":"share-token"}'})
    headers = {"Authorization": "Bearer share-token"}
    with TestClient(create_app(config)) as client:
        created = client.post("/shares", headers=headers, json={"game_id": "1"})
        assert created.status_code == 503
        assert "LOL_JWT_SECRET" in created.json()["detail"]
