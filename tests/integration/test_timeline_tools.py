import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.core.tool import ToolArgumentsError
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import GameEvent, GoldPoint, Match
from lol_agent.tools.registry import review_tools


def test_gold_change_cites_both_real_snapshots():
    fixture = Path(__file__).resolve().parents[2] / "evals/fixtures/cn-review-001.json"
    match = load_match(fixture, 6)
    tools = review_tools(match, [], None)
    result = tools.invoke("gold_change_between", {"start_minute": 10, "end_minute": 15})
    assert result["change"] == 819
    assert [end["gold_delta"] for end in result["endpoints"]] == [-2106, -1287]
    assert list(result["sources"]) == ["CN-REVIEW-001@10m", "CN-REVIEW-001@15m"]
    missing = tools.invoke("gold_change_between", {"start_minute": 10, "end_minute": 120})
    assert missing["missing_minutes"] == [120] and "change" not in missing
    assert "get_training_progress" not in tools
    with pytest.raises(ToolArgumentsError):
        tools.invoke("lane_gold", {"minute": 10, "user": "another-user"})


def test_web_question_uses_interval_tools_and_returns_verifiable_evidence(tmp_path):
    match = Match(match_id="interval", server="HN1", patch="16.1", frames=[], gold_points=[
        GoldPoint(timestamp_ms=600_100, team_delta=-1000), GoldPoint(timestamp_ms=900_500, team_delta=300),
    ], key_events=[
        GameEvent(timestamp_ms=950_000, kind="ELITE_MONSTER_KILL", target="DRAGON"),
        GameEvent(timestamp_ms=870_000, kind="CHAMPION_KILL", killer_id=1, victim_id=6, position={"x": 3}),
        GameEvent(timestamp_ms=960_000, kind="BUILDING_KILL", killer_id=3, target="TOWER"),
        GameEvent(timestamp_ms=960_001, kind="CHAMPION_KILL", killer_id=8, victim_id=4),
    ])
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"a":"timeline-test-token"}'})
    headers = {"Authorization": "Bearer timeline-test-token"}
    payload = {"match": match.model_dump()}
    with TestClient(create_app(settings)) as client:
        review = "/sessions/web-interval/review"
        streamed = client.post(f"{review}/stream", headers=headers, json={
            **payload, "minute": 15, "question": "14:30 到 16:00 有哪些击杀和推塔？",
        })
        events = [json.loads(line[6:]) for line in streamed.text.splitlines() if line.startswith("data: ")]
        result = next(event["result"] for event in events if event["type"] == "done")
        evidence = result["evidence"][0]
        assert evidence["tool"] == "list_match_events"
        assert [event["timestamp_ms"] for event in evidence["events"]] == [870_000, 960_000]
        assert evidence["events"][0]["victim_id"] == 6
        assert all(f"[{source}]" in result["answer"] for source in evidence["sources"])

        gold = client.post(review, headers=headers, json={
            **payload, "question": "10 分钟到 15 分钟，全队经济差变化多少？",
        }).json()["evidence"][0]
        assert gold["tool"] == "gold_change_between" and gold["change"] == 1300
        assert list(gold["sources"]) == ["interval@team-gold-600100ms", "interval@team-gold-900500ms"]

        reversed_range = client.post(review, headers=headers, json={
            **payload, "question": "16 到 14 分钟有哪些关键事件？",
        }).json()["evidence"][0]
        assert reversed_range["code"] == "invalid_interval"
