from types import SimpleNamespace

from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.features.reports import service as reports_service
from lol_agent.features.reports.service import weekly_report
from lol_agent.features.training.models import CsGoal, CsSample, started_ms
from lol_agent.memory.sqlite import Memory
from lol_agent.security.identity import user_key


def cached_game(game_id, *, gold_delta=-150, cs_delta=-15, deaths=2, next_gold_delta=None,
                hoard=False, has_current_gold=True, win=True, champion_id=103, started_at=None):
    metadata = {
        "game_id": str(game_id), "player_id": 3,
        "participants": [
            {"participantId": 3, "teamId": 100, "championId": champion_id, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE"},
        ],
        "platformId": "HN1", "gameVersion": "16.22",
        "started_at": started_at or f"2026-11-{int(game_id):02d}T00:00:00Z",
        "win": win, "queue_id": 420,
    }
    events = {minute: [] for minute in range(8, 13)}
    for index in range(deaths):
        minute = 8 + index % 5
        events[minute].append({"type": "CHAMPION_KILL", "timestamp": minute * 60000 + index,
                               "killerId": 6, "victimId": 3})
    frames = []
    for minute in range(8, 13):
        own_gold = 3200 + (minute - 10) * 200
        delta = next_gold_delta if minute == 11 and next_gold_delta is not None else gold_delta
        own_cs = 80 + (minute - 10) * 8
        own = {"totalGold": own_gold, "level": 9, "minionsKilled": own_cs, "jungleMinionsKilled": 0}
        enemy = {"totalGold": own_gold - delta, "level": 9, "minionsKilled": own_cs - cs_delta,
                 "jungleMinionsKilled": 0}
        if has_current_gold:
            own["currentGold"] = (1500 + 50 * (minute - 9)) if hoard and 9 <= minute <= 11 else 300 + minute * 20
            enemy["currentGold"] = 400 + minute * 10
        frames.append({"timestamp": minute * 60000, "participantFrames": {"3": own, "6": enemy},
                       "events": events[minute]})
    return metadata, frames


def seed(tmp_path, user, account, games, *, history_only=()):
    owner = user_key(f"{user}\0{account}")
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, owner, user)
        for metadata, frames in games:
            timeline_cache.save_timeline(db, owner, metadata, frames)
        rows = [{"game_id": int(metadata["game_id"]), "started_at": metadata["started_at"],
                 "champion_id": metadata["participants"][0]["championId"], "win": metadata["win"],
                 "queue_id": 420} for metadata, _ in games]
        for game_id, started_at in history_only:
            rows.append({"game_id": int(game_id), "started_at": started_at,
                         "champion_id": 103, "win": True, "queue_id": 420})
        rows.sort(key=lambda row: int(row["game_id"]), reverse=True)
        timeline_cache.save_history(db, owner, rows)
    return owner


def test_weekly_report_offline_aggregates_trends_training_and_weaknesses(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, lockfile=None)
    gold_deltas = [-900, -500, -500, -500, 100, 100, 100]
    cs_deltas = [-20, -18, -16, -12, -8, -14, -22]
    deaths = [2, 2, 3, 6, 5, 6, 5]
    games = []
    for index, game_id in enumerate(range(1, 8)):
        games.append(cached_game(
            game_id, gold_delta=gold_deltas[index], cs_delta=cs_deltas[index],
            deaths=deaths[index],
            next_gold_delta=gold_deltas[index] + 400 if game_id >= 4 else None,
            hoard=game_id in {2, 7}, win=game_id % 2 == 1,
        ))
    owner = seed(tmp_path, "weekly", "acct-1", games)
    memory = Memory(tmp_path)
    baseline = CsSample(
        game_id="4", metric="cs", position="MIDDLE", timestamp_ms=600000,
        player_value=80, opponent_value=92, player_cs=80, opponent_cs=92, delta=-12,
        source="HN1:4@600000ms", status="met",
    )
    goal = CsGoal(baseline=baseline, started_ms=started_ms("2026-11-04T00:00:00Z"),
                  server="HN1", metric="cs", threshold=12)
    memory.decide(owner, "weekly-goal", "save_training_goal", True, goal.model_dump_json())

    def fail_connect(lockfile):
        raise AssertionError("缓存已足够生成周报时不应连接客户端")

    monkeypatch.setattr(reports_service, "connect", fail_connect)
    report = weekly_report(settings, memory, "weekly", limit=10)

    assert report["available"] is True
    assert report["overview"] == {"games": 7, "verified": 7, "pending": 0, "wins": 4, "losses": 3}
    assert report["limit"] == 10
    assert [match["game_id"] for match in report["matches"]] == [str(i) for i in range(1, 8)]
    assert [match["gold_delta"] for match in report["matches"]] == gold_deltas
    assert [match["cs_delta"] for match in report["matches"]] == cs_deltas
    assert [match["deaths"] for match in report["matches"]] == deaths
    assert report["matches"][0]["source"] == "1@10m"
    assert report["trends"]["series"] == {"gold_delta": gold_deltas, "cs_delta": cs_deltas,
                                           "deaths": deaths}
    assert report["trends"]["average"] == {"gold_delta": -300.0, "cs_delta": -15.7, "deaths": 4.1}
    assert report["trends"]["trend"] == {"gold_delta": 600.0, "cs_delta": 0.7, "deaths": 1.7}

    training = report["training"]
    assert training["mode"] == "cache"
    assert training["goal"]["baseline"]["game_id"] == "4"
    assert training["goal"]["threshold"] == 12
    assert [(sample["game_id"], sample["status"]) for sample in training["matches"]] == [
        ("5", "met"), ("6", "missed"), ("7", "missed"),
    ]
    assert (training["same_position"], training["verified"], training["met"]) == (3, 3, 1)
    assert training["goal"]["baseline"]["source"] in report["evidence"]["sources"]

    kinds = [item["kind"] for item in report["weaknesses"]]
    assert kinds == ["deaths", "cs_deficit", "gold_swing", "unspent_gold"]
    for weakness in report["weaknesses"]:
        assert weakness["game_ids"] and weakness["sources"]
        assert all(source in report["evidence"]["sources"] for source in weakness["sources"])
    deaths_weakness = report["weaknesses"][0]
    assert deaths_weakness["game_ids"] == ["4", "5", "6", "7"]
    assert [sample for sample in training["matches"] if sample["status"] == "met"]
    swing = report["weaknesses"][2]
    assert swing["sources"][0] == "4@gold-timeline"
    hoard = report["weaknesses"][3]
    assert set(hoard["game_ids"]) == {"2", "7"}
    assert all(source.endswith("m-unspent") for source in hoard["sources"])

    markdown = report["markdown"]
    assert markdown.startswith("# Reflow 周报")
    assert "## 趋势变化" in markdown and "+600 金币" in markdown
    assert "## 训练目标" in markdown
    assert "10 分钟补刀差较对位最多落后 12 刀" in markdown
    assert "已确认 3/3 场同位置对局" in markdown
    assert "## 重复出现的问题" in markdown and "死亡次数偏高" in markdown
    assert "## 证据来源" in markdown and "4@10m" in markdown


def test_weekly_report_reports_missing_data_without_fabrication(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, lockfile=None)
    games = [
        cached_game(1, gold_delta=-300, cs_delta=-20, deaths=6, has_current_gold=False),
        cached_game(2, gold_delta=-250, cs_delta=-16, deaths=5, has_current_gold=False),
    ]
    seed(tmp_path, "weekly", "acct-1", games,
         history_only=[(3, "2026-11-03T00:00:00Z")])
    memory = Memory(tmp_path)
    monkeypatch.setattr(reports_service, "connect", lambda lockfile: (_ for _ in ()).throw(
        AssertionError("不应连接客户端")))
    report = weekly_report(settings, memory, "weekly")

    assert report["overview"] == {"games": 3, "verified": 2, "pending": 1, "wins": 3, "losses": 0}
    pending = report["matches"][2]
    assert pending["available"] is False and pending["reason"] == "尚未同步这局的时间线"
    assert [item["kind"] for item in report["weaknesses"]] == ["deaths", "cs_deficit"]
    assert any("可用金币" in notice for notice in report["notices"])
    assert not any(source.endswith("-unspent") for source in report["evidence"]["sources"])
    assert report["training"]["goal"] is None
    assert "未生成推断" not in report["markdown"]
    assert "可用金币" in report["markdown"]


def test_weekly_report_empty_cache_offline_is_graceful(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path / "empty", lockfile=None)
    memory = Memory(tmp_path / "empty")

    def offline(lockfile):
        raise ClientError("客户端未启动")

    monkeypatch.setattr(reports_service, "connect", offline)
    report = weekly_report(settings, memory, "nobody", limit=10)
    assert report["available"] is False
    assert report["overview"]["games"] == 0
    assert report["matches"] == [] and report["weaknesses"] == []
    assert report["trends"]["trend"] == {"gold_delta": None, "cs_delta": None, "deaths": None}
    assert report["training"]["goal"] is None
    assert any("无法连接国服客户端" in notice for notice in report["notices"])
    assert "暂无可核对的对局时间线" in report["markdown"]
    assert "未生成推断" in report["markdown"]


def test_weekly_endpoint_offline_owner_scoped_and_validated(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"weekly":"weekly-token","other":"other-token"}',
    })
    owner = user_key("weekly\0acct-1")
    seed(tmp_path, "weekly", "acct-1", [
        cached_game(101, gold_delta=-300, cs_delta=-20, deaths=6, hoard=True),
        cached_game(102, gold_delta=-250, cs_delta=-16, deaths=5, hoard=True),
    ])
    with timeline_cache.archive(tmp_path) as db:
        timeline_cache.register_owner(db, user_key("other\0acct-2"), "other")

    def offline(lockfile):
        raise ClientError("客户端未启动")

    monkeypatch.setattr(reports_service, "connect", offline)
    headers = {"Authorization": "Bearer weekly-token"}

    with TestClient(create_app(settings)) as client:
        assert client.get("/reports/weekly").status_code == 401
        response = client.get("/reports/weekly?limit=10", headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["overview"]["verified"] == 2
        assert {item["kind"] for item in body["weaknesses"]} == {"deaths", "cs_deficit", "unspent_gold"}
        assert body["markdown"].startswith("# Reflow 周报")
        assert body["evidence"]["game_ids"] == ["101", "102"]

        other = client.get("/reports/weekly", headers={"Authorization": "Bearer other-token"})
        assert other.status_code == 200
        assert other.json()["available"] is False
        assert other.json()["notices"]

        assert client.get("/reports/weekly?limit=0", headers=headers).status_code == 422
        assert client.get("/reports/weekly?limit=21", headers=headers).status_code == 422
