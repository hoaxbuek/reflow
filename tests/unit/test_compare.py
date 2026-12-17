from types import SimpleNamespace

import pytest

from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.features.compare import service as compare_service
from lol_agent.features.compare.service import CompareError, compare_matches, parse_game_ids
from lol_agent.security.identity import user_key


def cached_game(game_id, *, champion=103, opponent=157, gold=(-150, -250, -200),
                cs=(-15, -15, -10), deaths=2, minutes=(10, 15, 20)):
    metadata = {
        "game_id": str(game_id), "player_id": 3,
        "participants": [
            {"participantId": 3, "teamId": 100, "championId": champion, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": opponent, "teamPosition": "MIDDLE"},
        ],
        "platformId": "HN1", "gameVersion": "16.22",
        "started_at": f"2026-11-{int(game_id) % 28 + 1:02d}T00:00:00Z",
        "win": int(game_id) % 2 == 1, "queue_id": 420,
    }
    frames = []
    for index, minute in enumerate(minutes):
        delta = gold[index] if index < len(gold) else gold[-1]
        cs_delta = cs[index] if index < len(cs) else cs[-1]
        own_gold = 3200 + (minute - 10) * 200
        own_cs = 80 + (minute - 10) * 8
        frames.append({
            "timestamp": minute * 60000,
            "participantFrames": {
                "3": {"totalGold": own_gold, "level": 9 + index, "minionsKilled": max(0, own_cs),
                      "jungleMinionsKilled": 0},
                "6": {"totalGold": own_gold - delta, "level": 9 + index,
                      "minionsKilled": max(0, own_cs - cs_delta), "jungleMinionsKilled": 0},
            },
            "events": [{"type": "CHAMPION_KILL", "timestamp": minute * 60000, "killerId": 6, "victimId": 3}]
            if index < deaths else [],
        })
    # Ensure the death count matches exactly even when it exceeds the frame count.
    placed = sum(len(frame["events"]) for frame in frames)
    if placed < deaths:
        frames[0]["events"].extend(
            {"type": "CHAMPION_KILL", "timestamp": 1000 + i, "killerId": 6, "victimId": 3}
            for i in range(deaths - placed))
    return metadata, frames


def seed(settings, user, account, games):
    owner = user_key(f"{user}\0{account}")
    with timeline_cache.archive(settings.data_dir) as db:
        timeline_cache.register_owner(db, owner, user)
        for game_id, metadata, frames in games:
            timeline_cache.save_timeline(db, owner, metadata, frames)
        timeline_cache.save_history(db, owner, [
            {"game_id": int(game_id), "started_at": metadata.get("started_at"),
             "champion_id": metadata["participants"][0]["championId"], "win": metadata.get("win"),
             "queue_id": 420}
            for game_id, metadata, _ in games
        ])
    return owner


def test_compare_parses_two_or_three_unique_game_ids():
    assert parse_game_ids("101,102") == ["101", "102"]
    assert parse_game_ids(["101", " 102 ", "103"]) == ["101", "102", "103"]
    for raw in ("", "101", "101,101", "101,102,103,104", "101,bad id", "101,"):
        with pytest.raises(CompareError):
            parse_game_ids(raw)


def test_compare_uses_cached_minutes_deltas_and_findings_offline(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, lockfile=None)
    first = cached_game("101", champion=103, opponent=157, gold=(-150, -250, -200),
                        cs=(-15, -15, -10), deaths=2)
    second = cached_game("102", champion=157, opponent=103, gold=(-120, -400, -500),
                         cs=(-8, -15, -10), deaths=6)
    seed(settings, "cmp", "acct-1", [("101", *first), ("102", *second)])

    def fail_connect(lockfile):
        raise AssertionError("缓存已包含两场时间线时不应连接客户端")

    monkeypatch.setattr(compare_service, "connect", fail_connect)

    result = compare_matches(settings, "cmp", "101,102")

    assert result["count"] == 2
    assert result["game_ids"] == ["101", "102"]
    assert result["key_minutes"] == [10, 15, 20]
    assert [match["game_id"] for match in result["matches"]] == ["101", "102"]
    first_entry, second_entry = result["matches"]
    assert (first_entry["champion_id"], first_entry["opponent_champion_id"]) == (103, 157)
    assert (second_entry["champion_id"], second_entry["opponent_champion_id"]) == (157, 103)
    assert (first_entry["result"], second_entry["result"]) == ("胜利", "失败")
    assert (first_entry["deaths"], second_entry["deaths"]) == (2, 6)
    assert first_entry["minutes"]["10"]["gold_delta"] == -150
    assert first_entry["minutes"]["15"]["gold_delta"] == -250
    assert first_entry["minutes"]["20"]["gold_delta"] == -200
    assert second_entry["minutes"]["10"]["gold_delta"] == -120
    assert first_entry["minutes"]["10"]["cs_delta"] == -15
    assert second_entry["minutes"]["10"]["cs_delta"] == -8
    assert first_entry["lane"] == {
        "minute": 10, "cs": 80, "opponent_cs": 95, "cs_delta": -15,
        "gold": 3200, "opponent_gold": 3350, "gold_delta": -150, "source": "101@10m",
    }
    assert second_entry["lane"]["cs_delta"] == -8
    assert second_entry["sources"] == ["102@10m", "102@15m", "102@20m", "102@deaths"]

    delta = result["deltas"][0]
    assert (delta["game_id"], delta["against"]) == ("102", "101")
    assert delta["minutes"]["10"] == {"gold_delta": 30, "cs_delta": 7, "level_delta": 0}
    assert delta["minutes"]["15"]["gold_delta"] == -150
    assert delta["deaths"] == 4

    kinds = [finding["kind"] for finding in result["findings"]]
    assert kinds == ["gold_delta_deficit", "cs_delta_deficit", "deaths_variance"]
    for finding in result["findings"]:
        assert finding["sources"]
        assert all(source in result["sources"] for source in finding["sources"])
        assert any(f"[{source}]" in finding["text"] for source in finding["sources"])
    assert result["context"]["same_champion"] is False
    assert result["context"]["same_position"] is True
    assert "[101@10m]" in result["text"]


def test_compare_falls_back_to_available_minutes_and_reports_missing(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, lockfile=None)
    first = cached_game("201", minutes=(5, 12), gold=(-100, -160), cs=(-4, -6), deaths=1)
    second = cached_game("202", minutes=(5, 12), gold=(-300, -360), cs=(-12, -14), deaths=1)
    seed(settings, "cmp", "acct-1", [("201", *first), ("202", *second)])
    monkeypatch.setattr(compare_service, "connect", lambda lockfile: (_ for _ in ()).throw(
        AssertionError("不应连接客户端")))
    result = compare_matches(settings, "cmp", ["201", "202"])
    assert result["key_minutes"] == [5, 12]
    assert sorted(result["matches"][0]["minutes"]) == ["12", "5"]
    assert result["matches"][0]["minutes"]["5"]["gold_delta"] == -100
    assert result["findings"][0]["kind"] == "gold_delta_deficit"
    assert any(finding["kind"] == "cs_delta_deficit" for finding in result["findings"])

    def offline(lockfile):
        raise ClientError("客户端未启动")

    monkeypatch.setattr(compare_service, "connect", offline)
    with pytest.raises(ClientError, match="999"):
        compare_matches(settings, "cmp", ["201", "999"])
    with pytest.raises(CompareError):
        compare_matches(settings, "cmp", ["201", "201"])


def test_compare_three_matches_marks_lead_and_recurring_high_deaths(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, lockfile=None)
    games = [
        ("301", *cached_game("301", gold=(120,), cs=(5,), deaths=5, minutes=(10,))),
        ("302", *cached_game("302", gold=(200,), cs=(10,), deaths=6, minutes=(10,))),
        ("303", *cached_game("303", gold=(80,), cs=(2,), deaths=7, minutes=(10,))),
    ]
    seed(settings, "cmp", "acct-1", games)
    monkeypatch.setattr(compare_service, "connect", lambda lockfile: (_ for _ in ()).throw(
        AssertionError("不应连接客户端")))
    result = compare_matches(settings, "cmp", "301,302,303")
    assert result["key_minutes"] == [10]
    assert len(result["deltas"]) == 2
    kinds = [finding["kind"] for finding in result["findings"]]
    assert "gold_delta_lead" in kinds and "cs_delta_lead" in kinds
    assert "deaths_high" in kinds
    deaths = next(finding for finding in result["findings"] if finding["kind"] == "deaths_high")
    assert all(source.endswith("@deaths") for source in deaths["sources"])
    assert result["context"]["same_champion"] is True
