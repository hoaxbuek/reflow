from contextlib import nullcontext
from types import SimpleNamespace

from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.domain.review import Frame, GameEvent, GoldPoint, Match
from lol_agent.features.trends import service
from lol_agent.features.trends.service import _average, _sample, _trend
from lol_agent.security.identity import user_key


def make_match(deaths=2, gold_delta=-410, cs_delta=-12, team_delta=-1230, level_delta=-1):
    frame = Frame(minute=10, player_gold=3200, opponent_gold=3200 - gold_delta,
                  timestamp_ms=600000, level=9, lane_cs=80, jungle_cs=0,
                  opponent_level=9 - level_delta, opponent_lane_cs=80 - cs_delta, opponent_jungle_cs=0)
    events = [GameEvent(timestamp_ms=120000 * (index + 1), kind="CHAMPION_KILL", killer_id=6, victim_id=3)
              for index in range(deaths)]
    return Match(match_id="DEMO-TREND", server="艾欧尼亚", patch="16.22", frames=[frame], player_id=3,
                 gold_points=[GoldPoint(timestamp_ms=600000, team_delta=team_delta)], key_events=events)


def cached_game(game_id, *, gold_delta=-410, cs_delta=-12, deaths=2):
    """Build metadata/frames matching the archived timeline schema."""
    metadata = {
        "game_id": str(game_id),
        "player_id": 3,
        "participants": [
            {"participantId": 3, "teamId": 100, "championId": 103, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE"},
        ],
        "platformId": "HN1",
        "gameVersion": "16.22",
    }
    frames = [{
        "timestamp": 600000,
        "participantFrames": {
            "3": {"totalGold": 3200, "level": 9, "minionsKilled": 80, "jungleMinionsKilled": 0},
            "6": {"totalGold": 3200 - gold_delta, "level": 9, "minionsKilled": 80 - cs_delta,
                  "jungleMinionsKilled": 0},
        },
        "events": [{"type": "CHAMPION_KILL", "timestamp": 120000 * (index + 1),
                    "killerId": 6, "victimId": 3} for index in range(deaths)],
    }]
    return metadata, frames


def test_sample_reports_all_metrics():
    sample = _sample(make_match())
    assert sample["available"] is True
    assert sample["gold_delta"] == -410
    assert sample["team_delta"] == -1230
    assert sample["cs_delta"] == -12
    assert sample["level_delta"] == -1
    assert sample["deaths"] == 2
    assert sample["source"] == "DEMO-TREND@10m"


def test_sample_without_ten_minute_frame():
    match = Match(match_id="DEMO-NO10", server="艾欧尼亚", patch="16.22",
                  frames=[Frame(minute=5, player_gold=900, timestamp_ms=300000)])
    assert _sample(match) == {"available": False, "reason": "缺少 10 分钟快照"}


def test_average_ignores_missing_values():
    assert _average([1, None, 3]) == 2.0
    assert _average([None, None]) is None


def test_trend_compares_recent_three_with_previous_three():
    # 之前三场平均 -500，最近三场平均 -100，属于在变好。
    assert _trend([-500, -500, -500, -100, -100, -100]) == 400.0
    assert _trend([-100, -100, -100]) is None
    assert _trend([-500, -500, -100, -100, -100]) is None
    assert _trend([-700, -500, None, -500, -100, -100, -100]) is None


def test_trend_series_reads_cached_history_without_client(tmp_path, monkeypatch):
    settings = SimpleNamespace(lockfile=None, data_dir=tmp_path)
    owner = user_key("user\0test-account")
    deltas = {"1": -900, "2": -500, "3": -500, "4": -500, "5": 100, "6": 100, "7": 100}
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, owner, "user")
        for game_id, delta in deltas.items():
            metadata, frames = cached_game(game_id, gold_delta=delta)
            timeline_cache.save_timeline(db, owner, metadata, frames)
        timeline_cache.save_history(db, owner, [
            {"game_id": int(game_id), "started_at": f"2026-11-{int(game_id):02d}T00:00:00Z",
             "champion_id": 103, "win": int(game_id) % 2 == 0, "queue_id": 420}
            for game_id in range(7, 0, -1)
        ])

    def fail_connect(lockfile):
        raise AssertionError("缓存已有战绩时趋势页不应连接客户端")

    monkeypatch.setattr(service, "connect", fail_connect)

    result = service.trend_series(settings, "user")

    assert [item["game_id"] for item in result["matches"]] == list(deltas)
    assert result["series"]["gold_delta"] == list(deltas.values())
    assert result["trend"]["gold_delta"] == 600.0
    assert (result["count"], result["verified"], result["pending"]) == (7, 7, 0)
    assert result["matches"][0]["champion_id"] == 103
    assert result["matches"][0]["win"] is False


def test_trend_series_falls_back_to_cached_timeline_metadata(tmp_path, monkeypatch):
    settings = SimpleNamespace(lockfile=None, data_dir=tmp_path)
    owner = user_key("legacy\0account-1")
    metadata, frames = cached_game("42", gold_delta=-200, cs_delta=5, deaths=3)
    metadata.update({"started_at": "2026-11-12T04:11:23.404Z", "win": True, "queue_id": 420})
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.save_timeline(db, owner, metadata, frames)

    monkeypatch.setattr(service, "connect", lambda lockfile: (_ for _ in ()).throw(
        AssertionError("单账号旧缓存应可离线读取")))

    result = service.trend_series(settings, "legacy")

    assert result["count"] == 1 and result["verified"] == 1 and result["pending"] == 0
    item = result["matches"][0]
    assert item["game_id"] == "42"
    assert item["champion_id"] == 103 and item["position"] == "MIDDLE"
    assert item["win"] is True and item["gold_delta"] == -200
    assert item["source"] == "42@10m"


def test_trend_series_bootstraps_cache_from_lcu_then_reads_offline(tmp_path, monkeypatch):
    settings = SimpleNamespace(lockfile=None, data_dir=tmp_path)
    client = SimpleNamespace(
        account=lambda: "test-account",
        history=lambda limit, puuid: [
            {"game_id": 2, "started_at": "2026-11-12T04:30:00Z", "champion_id": 103, "win": True},
            {"game_id": 1, "started_at": "2026-11-12T04:00:00Z", "champion_id": 157, "win": False},
        ],
    )
    calls = []

    def connect(lockfile):
        calls.append(lockfile)
        return nullcontext(client)

    monkeypatch.setattr(service, "connect", connect)

    result = service.trend_series(settings, "user")

    assert calls == [None]
    assert [item["game_id"] for item in result["matches"]] == ["1", "2"]
    assert (result["count"], result["verified"], result["pending"]) == (2, 0, 2)
    assert all(item["reason"] == "尚未同步这局的时间线" for item in result["matches"])
    with timeline_cache.archive(tmp_path) as db:
        assert timeline_cache.owners_for_user(db, "user") == [user_key("user\0test-account")]
        assert {row["game_id"] for row in timeline_cache.read_history(db, user_key("user\0test-account"))} == {1, 2}

    def fail_connect(lockfile):
        raise ClientError("客户端已关闭")

    monkeypatch.setattr(service, "connect", fail_connect)
    cached = service.trend_series(settings, "user")
    assert [item["game_id"] for item in cached["matches"]] == ["1", "2"]


def test_trends_endpoint_serves_cached_games_with_client_closed(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"trend":"trend-token"}',
    })
    owner = user_key("trend\0account-1")
    metadata, frames = cached_game("4242", gold_delta=-150, cs_delta=4, deaths=1)
    metadata.update({"started_at": "2026-11-12T04:11:23.404Z", "win": True, "queue_id": 420})
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, owner, "trend")
        timeline_cache.save_timeline(db, owner, metadata, frames)
        timeline_cache.save_history(db, owner, [{
            "game_id": 4242, "started_at": "2026-11-12T04:11:23.404Z",
            "champion_id": 103, "win": True, "queue_id": 420,
        }])

    monkeypatch.setattr(service, "connect", lambda lockfile: (_ for _ in ()).throw(
        ClientError("客户端已关闭")))

    with TestClient(create_app(settings)) as client:
        response = client.get("/trends?limit=20", headers={"Authorization": "Bearer trend-token"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["count"] == 1 and body["verified"] == 1
        assert body["matches"][0]["game_id"] == "4242"
        assert body["matches"][0]["gold_delta"] == -150
