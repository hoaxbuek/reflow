import json
from contextlib import contextmanager

import evals.real_input_acceptance as acceptance
from evals.real_input_acceptance import evaluate_cache, evaluate_rofl, probe_live
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.data_sources.cn.timeline_cache import archive, save_timeline


def _make_cache(directory):
    metadata = {
        "game_id": "42",
        "player_id": 1,
        "platformId": "HN1",
        "gameVersion": "16.23",
        "participants": [
            {"participantId": 1, "teamId": 100, "championId": 103, "teamPosition": "MIDDLE"},
            {"participantId": 6, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE"},
        ],
    }
    frames = [{
        "timestamp": 600000,
        "participantFrames": {
            "1": {"totalGold": 4200, "currentGold": 800, "level": 8},
            "6": {"totalGold": 4400, "currentGold": 900, "level": 9},
        },
        "events": [{
            "type": "CHAMPION_KILL",
            "timestamp": 600100,
            "killerId": 1,
            "victimId": 6,
        }],
    }]
    with archive(directory) as db:
        save_timeline(db, "private-owner", metadata, frames)
    return directory / "match-history.sqlite3"


def test_read_only_cache_acceptance_runs_real_review_and_rofl(tmp_path):
    cache = _make_cache(tmp_path / "source")
    before = cache.read_bytes()

    report, matches = evaluate_cache(cache, tmp_path / "work")

    assert cache.read_bytes() == before
    assert report["input"]["unchanged"] is True
    assert report["summary"] == {
        "games": 1,
        "parsed": 1,
        "failed": 0,
        "automatic_opponents": 1,
        "incomplete_rosters": 1,
        "raw_frames": 1,
        "normalized_frames": 1,
        "key_events": 1,
    }
    assert report["review"]["status"] == "passed"
    assert report["review"]["expected_delta"] == -200
    assert report["review"]["citation_ids"] == ["42@10m"]
    assert "private-owner" not in json.dumps(report)

    rofl = tmp_path / "HN1-42.rofl"
    rofl.write_bytes(b"unit-test-rofl")
    replay = evaluate_rofl(rofl, matches)
    assert replay["status"] == "passed"
    assert replay["minute_count"] == 1
    assert replay["event_counts"] == {"CHAMPION_KILL": 1}
    assert "unit-test-rofl" not in json.dumps(replay)


def test_rofl_without_matching_timeline_is_blocked(tmp_path):
    rofl = tmp_path / "HN1-43.rofl"
    rofl.write_bytes(b"local-only")

    result = evaluate_rofl(rofl, {})

    assert result["status"] == "blocked"
    assert result["exists"] is True
    assert result["size_bytes"] == len(b"local-only")
    assert result["content_use"] == "local-sha256-only"


def test_rofl_uses_live_loader_for_non_latest_game(tmp_path):
    cache = _make_cache(tmp_path / "source")
    _, matches = evaluate_cache(cache, tmp_path / "work")
    match = next(iter(matches.values())).model_copy(update={"match_id": "43"})
    rofl = tmp_path / "HN1-43.rofl"
    rofl.write_bytes(b"local-rofl")
    calls = []

    def load(game_id):
        calls.append(game_id)
        return match

    other_match = match.model_copy(update={"match_id": "99"})
    result = evaluate_rofl(rofl, {}, live_match=other_match, match_loader=load)

    assert result["status"] == "passed"
    assert result["game_id"] == "43"
    assert calls == ["43"]


def test_live_lcu_offline_is_explicit():
    @contextmanager
    def offline(_lockfile):
        raise ClientError("客户端离线")
        yield

    result, match = probe_live(connector=offline)

    assert result == {"status": "unavailable", "connected": False, "error": "客户端离线"}
    assert match is None


def test_require_live_rejects_partial_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(acceptance, "run_acceptance", lambda *args: {"status": "partial"})
    monkeypatch.setattr(acceptance, "render_markdown", lambda report: "partial\n")

    code = acceptance.main([
        "--work-dir", str(tmp_path / "work"),
        "--report", str(tmp_path / "report.json"),
        "--markdown", str(tmp_path / "report.md"),
        "--require-live",
    ])

    assert code == 1
    capsys.readouterr()
