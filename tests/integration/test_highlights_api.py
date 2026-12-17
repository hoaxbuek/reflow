from contextlib import nullcontext
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from evals.fixture_replay import FIXTURE_DIR, fixture_connects
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline, timeline_cache
from lol_agent.data_sources.cn.fixture_client import FixtureLeagueClient
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.data_sources.cn.timeline import sync_recent
from lol_agent.features.highlights import service as highlights_service
from lol_agent.security.identity import user_key


def fixture_settings(tmp_path):
    return Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"fixture":"fixture-token","other":"other-token"}',
        "LOL_JWT_SECRET": "highlights-test-secret",
        "LOL_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
    })


def seed_fixture_cache(settings, user="fixture"):
    with fixture_connects(FixtureLeagueClient(FIXTURE_DIR)):
        assert sync_recent(settings, user) == 3


def test_fixture_highlights_and_recap_endpoints_are_cache_first(tmp_path, monkeypatch):
    settings = fixture_settings(tmp_path)
    seed_fixture_cache(settings)
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, user_key("other\0acct-2"), "other")
    calls = []

    def offline(lockfile):
        calls.append(lockfile)
        raise ClientError("客户端未启动")

    monkeypatch.setattr(highlights_service, "connect", offline)
    headers = {"Authorization": "Bearer fixture-token"}

    with TestClient(create_app(settings)) as http:
        assert http.get("/matches/900003/highlights").status_code == 401
        response = http.get("/matches/900003/highlights", headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["game_id"] == "900003" and body["match_id"] == "900003"
        assert body["available"] is True
        assert body["count"] == len(body["windows"]) == 5
        assert body["total_candidates"] >= body["count"]
        assert [window["rank"] for window in body["windows"]] == [1, 2, 3, 4, 5]
        kinds = {window["kind"] for window in body["windows"]}
        assert "building" in kinds
        assert kinds & {"gold_crossing", "gold_swing"}
        for window in body["windows"]:
            assert window["start_ms"] <= window["end_ms"]
            assert window["start_label"] and window["end_label"]
            assert window["title"] and window["reason"]
            assert window["evidence"]
            assert "因为" not in window["reason"] and "导致" not in window["reason"]
            for source in window["evidence"]:
                assert source in body["sources"]
        assert body["media"]["video_available"] is False
        assert body["media"]["replay_file_available"] is False
        assert body["media"]["kind"] == "metadata_only"
        assert "视频" in body["media"]["note"] and "元数据" in body["media"]["note"]
        assert body["limitations"]
        assert body["data_policy"] == "deterministic_cache_only"

        again = http.get("/matches/900003/highlights", headers=headers)
        assert again.status_code == 200
        assert again.json()["windows"] == body["windows"]
        assert again.json()["evidence_ids"] == body["evidence_ids"]
        assert again.json()["sources"] == body["sources"]

        limited = http.get("/matches/900003/highlights?limit=2", headers=headers)
        assert limited.status_code == 200
        assert limited.json()["count"] == 2
        assert [window["rank"] for window in limited.json()["windows"]] == [1, 2]
        assert limited.json()["total_candidates"] == body["total_candidates"]
        for bad in ("/matches/900003/highlights?limit=0", "/matches/900003/highlights?limit=11"):
            assert http.get(bad, headers=headers).status_code == 422, bad

        recap = http.get("/matches/900003/recap-card?format=json", headers=headers)
        assert recap.status_code == 200, recap.text
        assert recap.headers["Cache-Control"] == "no-store"
        card = recap.json()
        assert card["game_id"] == "900003"
        assert card["result"] == "胜利" and card["win"] is True
        assert card["champion_id"] == 157 and card["opponent_champion_id"] == 103
        assert card["champion"]["label"] == "英雄 157"
        assert card["kda"] == {"kills": 4, "deaths": 6, "assists": 6, "ratio": 1.67}
        assert card["cs"] == 130
        metrics = {item["key"]: item for item in card["metrics"]}
        assert metrics["kda"]["text"] == "4 / 6 / 6"
        assert metrics["deaths"]["value"] == 6
        assert metrics["gold_delta_15"]["value"] == -450
        assert metrics["cs_delta_10"]["value"] == -22
        assert 1 <= len(card["top_highlights"]) <= 3
        assert card["top_highlights"][0]["rank"] == 1
        assert "900003@15m" in card["evidence_ids"]
        assert "900003@deaths" in card["evidence_ids"]
        assert all(source in card["sources"] for source in card["evidence_ids"])
        assert card["media"]["video_available"] is False
        assert card["media"]["kind"] == "metadata_only"
        assert card["limitations"]

        png = http.get("/matches/900003/recap-card", headers=headers)
        assert png.status_code == 200, png.text
        assert png.headers["content-type"] == "image/png"
        assert "reflow-recap-900003.png" in png.headers["content-disposition"]
        assert png.headers["Cache-Control"] == "no-store"
        assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(BytesIO(png.content)) as image:
            assert image.format == "PNG"
            assert image.width == 1200 and image.height > 600
        assert http.get("/matches/900003/recap-card?format=gif", headers=headers).status_code == 422
        assert calls == []  # cached reads never touched the client connection

        # Missing cache reports unavailable without crashing; other users cannot read this cache.
        missing = http.get("/matches/123456/highlights", headers=headers)
        assert missing.status_code == 503 and "123456" in missing.json()["detail"]
        assert http.get("/matches/123456/recap-card", headers=headers).status_code == 503
        other = http.get("/matches/900003/highlights",
                         headers={"Authorization": "Bearer other-token"})
        assert other.status_code == 503 and "900003" in other.json()["detail"]
        assert len(calls) == 3  # missing highlights + missing recap + other user


def test_share_highlights_and_recap_card_work_from_cache_without_client(tmp_path, monkeypatch):
    settings = fixture_settings(tmp_path)
    seed_fixture_cache(settings)
    from lol_agent.app import share_api
    from lol_agent.security.share import issue_share

    fixture_client = FixtureLeagueClient(FIXTURE_DIR)
    monkeypatch.setattr(share_api, "connect", lambda _lockfile: nullcontext(fixture_client))
    headers = {"Authorization": "Bearer fixture-token"}
    with TestClient(create_app(settings)) as http:
        created = http.post("/shares", headers=headers, json={"game_id": "900003"})
        assert created.status_code == 201, created.text
        token = created.json()["token"]

    connect_calls = []
    highlights_calls = []

    def offline_highlights(lockfile):
        highlights_calls.append(lockfile)
        raise ClientError("客户端未启动")

    def forbidden(*args, **kwargs):
        connect_calls.append((args, kwargs))
        raise AssertionError("带缓存归属的分享链接不应连接客户端")

    monkeypatch.setattr(highlights_service, "connect", offline_highlights)
    monkeypatch.setattr(timeline, "connect", forbidden)
    monkeypatch.setattr(share_api, "connect", forbidden)
    monkeypatch.setattr(share_api, "load_review_match", forbidden)

    with TestClient(create_app(settings)) as http:
        read = http.get(f"/shares/{token}")
        assert read.status_code == 200, read.text
        highlights = http.get(f"/shares/{token}/highlights")
        assert highlights.status_code == 200, highlights.text
        assert highlights.headers["Cache-Control"] == "no-store"
        shared = highlights.json()
        assert shared["game_id"] == "900003" and shared["count"] == 5
        assert shared["media"]["kind"] == "metadata_only"
        assert all(window["evidence"] for window in shared["windows"])

        recap = http.get(f"/shares/{token}/recap-card?format=json")
        assert recap.status_code == 200, recap.text
        assert recap.json()["result"] == "胜利"
        assert recap.json()["champion_id"] == 157
        assert recap.json()["media"]["video_available"] is False

        png = http.get(f"/shares/{token}/recap-card")
        assert png.status_code == 200
        assert png.headers["content-type"] == "image/png"
        assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert "reflow-recap-900003.png" in png.headers["content-disposition"]

        assert http.get("/shares/broken/highlights").status_code == 403
        assert http.get("/shares/broken/recap-card").status_code == 403

        # A share token for a game that is not cached returns 404 with a clear message.
        # Creating a token only needs the account; issue it directly to avoid another client call.
        owner = user_key("fixture\0reflow-fixture-puuid-0001")
        missing_token = issue_share(settings, "fixture", "999", owner=owner)["token"]
        missing = http.get(f"/shares/{missing_token}/highlights")
        assert missing.status_code == 404 and "缓存不存在" in missing.json()["detail"]
        missing_card = http.get(f"/shares/{missing_token}/recap-card")
        assert missing_card.status_code == 404
    assert highlights_calls == []
    assert connect_calls == []
