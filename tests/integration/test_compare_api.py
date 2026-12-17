from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.features.compare import service as compare_service
from lol_agent.security.identity import user_key


def cached_game(game_id, *, gold=-150, cs=-15, deaths=2):
    metadata = {
        "game_id": str(game_id), "player_id": 3,
        "participants": [
            {"participantId": 3, "teamId": 100, "championId": 103, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE"},
        ],
        "platformId": "HN1", "gameVersion": "16.22",
        "started_at": f"2026-11-{int(game_id) % 28 + 1:02d}T00:00:00Z",
        "win": int(game_id) % 2 == 1, "queue_id": 420,
    }
    frames = []
    for index, minute in enumerate((10, 15, 20)):
        own_gold = 3200 + index * 700
        own_cs = 70 + index * 30
        frames.append({
            "timestamp": minute * 60000,
            "participantFrames": {
                "3": {"totalGold": own_gold, "level": 9 + index, "minionsKilled": own_cs,
                      "jungleMinionsKilled": 0},
                "6": {"totalGold": own_gold - gold, "level": 9 + index,
                      "minionsKilled": own_cs - cs, "jungleMinionsKilled": 0},
            },
            "events": [{"type": "CHAMPION_KILL", "timestamp": minute * 60000 + i,
                        "killerId": 6, "victimId": 3}
                       for i in range(deaths) if i % 3 == index],
        })
    return metadata, frames


def seed(tmp_path, user, account, games):
    owner = user_key(f"{user}\0{account}")
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, owner, user)
        for metadata, frames in games:
            timeline_cache.save_timeline(db, owner, metadata, frames)
        timeline_cache.save_history(db, owner, [
            {"game_id": int(metadata["game_id"]), "started_at": metadata["started_at"],
             "champion_id": metadata["participants"][0]["championId"], "win": metadata["win"],
             "queue_id": 420}
            for metadata, _ in games
        ])


def test_compare_endpoint_serves_cached_games_without_client(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"cmp":"cmp-token","other":"other-token"}',
    })
    seed(tmp_path, "cmp", "acct-1", [
        cached_game("501", gold=-150, cs=-15, deaths=2),
        cached_game("502", gold=-120, cs=-8, deaths=6),
        cached_game("503", gold=-300, cs=-22, deaths=5),
    ])
    # 另一个账号命名空间存在时，用户只能看到自己注册的缓存。
    seed(tmp_path, "other", "acct-2", [cached_game("601")])

    def fail_connect(lockfile):
        raise ClientError("客户端未启动")

    monkeypatch.setattr(compare_service, "connect", fail_connect)
    headers = {"Authorization": "Bearer cmp-token"}

    with TestClient(create_app(settings)) as client:
        assert client.get("/compare?game_ids=501,502").status_code == 401
        response = client.get("/compare?game_ids=501,502", headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["count"] == 2
        assert body["game_ids"] == ["501", "502"]
        assert body["key_minutes"] == [10, 15, 20]
        assert [match["game_id"] for match in body["matches"]] == ["501", "502"]
        assert body["matches"][0]["minutes"]["10"]["gold_delta"] == -150
        assert body["matches"][1]["minutes"]["10"]["cs_delta"] == -8
        assert body["matches"][1]["deaths"] == 6
        assert any(finding["kind"] == "gold_delta_deficit" for finding in body["findings"])
        assert all(source in body["sources"] for finding in body["findings"]
                   for source in finding["sources"])

        posted = client.post("/compare", headers=headers, json={"game_ids": ["501", "502"]})
        assert posted.status_code == 200, posted.text
        assert posted.json()["findings"] == body["findings"]

        three = client.get("/compare?game_ids=501,502,503", headers=headers)
        assert three.status_code == 200 and three.json()["count"] == 3

        for bad in ("/compare?game_ids=501", "/compare?game_ids=501,501",
                    "/compare?game_ids=501,502,503,504", "/compare?game_ids=501,"):
            assert client.get(bad, headers=headers).status_code == 422, bad
        assert client.post("/compare", headers=headers, json={"game_ids": ["501"]}).status_code == 422
        assert client.post("/compare", headers=headers, json={"game_ids": ["501", "501"]}).status_code == 422
        assert client.post("/compare", headers=headers,
                           json={"game_ids": ["501", "502"], "extra": 1}).status_code == 422

        # 其他用户没有这份缓存归属，也不会看到这两局（离线时返回 503）。
        other = client.get("/compare?game_ids=501,502",
                           headers={"Authorization": "Bearer other-token"})
        assert other.status_code == 503
        assert "501" in other.json()["detail"]


def test_compare_endpoint_missing_cache_reports_unavailable(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"cmp":"cmp-token"}',
    })

    def offline(lockfile):
        raise ClientError("客户端未启动")

    monkeypatch.setattr(compare_service, "connect", offline)
    headers = {"Authorization": "Bearer cmp-token"}
    with TestClient(create_app(settings)) as client:
        response = client.get("/compare?game_ids=501,502", headers=headers)
        assert response.status_code == 503
        assert "501" in response.json()["detail"] and "502" in response.json()["detail"]
        assert client.get("/compare", headers=headers).status_code == 422
