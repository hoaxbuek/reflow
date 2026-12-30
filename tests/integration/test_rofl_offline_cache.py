import pytest
from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.data_sources.cn.timeline import load_cached_review_match_for_user
from lol_agent.data_sources.cn.timeline_cache import archive, register_owner, save_timeline
from lol_agent.security.identity import user_key


def _save_game(db, owner, user, game_id, gold=1000):
    register_owner(db, owner, user)
    metadata = {
        "game_id": str(game_id),
        "player_id": 1,
        "platformId": "HN1",
        "gameVersion": "16.24",
        "queue_id": 420,
        "participants": [
            {"participantId": 1, "teamId": 100, "championId": 103, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE"},
        ],
    }
    frames = [{
        "timestamp": 300_000,
        "participantFrames": {"1": {"totalGold": gold}, "6": {"totalGold": gold + 200}},
        "events": [{"type": "CHAMPION_KILL", "timestamp": 300_100, "killerId": 1, "victimId": 6}],
    }]
    save_timeline(db, owner, metadata, frames)


def _settings(tmp_path):
    return Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"owner":"owner-token","guest":"guest-token"}',
    })


def test_rofl_offline_uses_only_callers_cache_and_returns_503_when_missing(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    owner_a = user_key("owner\0account-a")
    owner_b = user_key("guest\0account-b")
    with archive(tmp_path) as db:
        _save_game(db, owner_a, "owner", 42, gold=1000)
        _save_game(db, owner_b, "guest", 99, gold=2000)

    def offline(_lockfile):
        raise ClientError("客户端已关闭")

    monkeypatch.setattr("lol_agent.data_sources.cn.timeline.connect", offline)
    with TestClient(create_app(settings)) as client:
        own = client.post(
            "/replay/file-analysis",
            headers={"Authorization": "Bearer owner-token"},
            json={"filename": "HN1-42.rofl"},
        )
        assert own.status_code == 200, own.text
        body = own.json()
        assert body["timeline_source"] == "cache"
        assert body["source"] == "42@gold-timeline"
        assert body["match"]["match_id"] == "42"

        foreign = client.post(
            "/replay/file-analysis",
            headers={"Authorization": "Bearer guest-token"},
            json={"filename": "HN1-42.rofl"},
        )
        assert foreign.status_code == 503
        assert "当前用户" in foreign.json()["detail"]

        guest_own = client.post(
            "/replay/file-analysis",
            headers={"Authorization": "Bearer guest-token"},
            json={"filename": "HN1-99.rofl"},
        )
        assert guest_own.status_code == 200
        assert guest_own.json()["match"]["match_id"] == "99"

        absent = client.post(
            "/replay/file-analysis",
            headers={"Authorization": "Bearer owner-token"},
            json={"filename": "HN1-777.rofl"},
        )
        assert absent.status_code == 503


def test_rofl_offline_rejects_ambiguous_game_id_across_bound_accounts(tmp_path):
    settings = _settings(tmp_path)
    owner_a = user_key("owner\0account-a")
    owner_c = user_key("owner\0account-c")
    with archive(tmp_path) as db:
        _save_game(db, owner_a, "owner", 42)
        _save_game(db, owner_c, "owner", 42)

    with pytest.raises(ClientError, match="多个"):
        load_cached_review_match_for_user(settings, "owner", "42")
