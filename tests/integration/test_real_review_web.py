import json

from fastapi.testclient import TestClient

from evals.real_review import SAMPLE
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match


def test_real_timeline_review_through_web_after_restart(tmp_path):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"web-acceptance":"timeline-test","another-user":"other-test"}',
        "LOL_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
    })
    match = load_match(SAMPLE, opponent_id=6)
    session = "/sessions/real-timeline-acceptance"
    headers = {"Authorization": "Bearer timeline-test"}

    def ask(client, question, **payload):
        response = client.post(f"{session}/review/stream", headers=headers, json={"question": question, **payload})
        response.raise_for_status()
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[0]["type"] == "start" and events[-1]["type"] == "done", events
        return events[-1]["result"]

    def verify(client, result, minute, timestamp, own, opponent, delta):
        source = f"CN-REVIEW-001@{minute}m"
        assert f"[{source}]" in result["answer"] and str(delta) in result["answer"]
        evidence = next(item for item in result["evidence"] if item.get("source") == source)
        assert (
            evidence["timestamp_ms"],
            evidence["player_gold"],
            evidence["opponent_gold"],
            evidence["gold_delta"],
        ) == (
            timestamp,
            own,
            opponent,
            delta,
        )
        assert any(item["id"] == source and item.get("timestamp_ms") == timestamp for item in result["citations"])
        entries = client.get(f"{session}/trace", headers=headers, params={"trace_id": result["trace_id"]})
        entries.raise_for_status()
        [entry] = entries.json()["entries"]
        assert entry["status"] == "completed"
        assert entry["result"]["citations"] == result["citations"]

    with TestClient(create_app(settings)) as client:
        client.get("/health").raise_for_status()
        first = ask(client, "15 分钟我差多少钱？", match=match.model_dump(mode="json"))
        verify(client, first, 15, 900298, 12736, 14023, -1287)

    with TestClient(create_app(settings)) as restarted:
        followup = ask(restarted, "那 10 分钟呢？")
        verify(restarted, followup, 10, 600125, 8037, 10143, -2106)
        cause = ask(restarted, "为什么落后？")
        verify(restarted, cause, 10, 600125, 8037, 10143, -2106)
        assert any(word in cause["answer"] for word in ("录像", "无法确定", "不能确定"))
        other = restarted.get(f"{session}/trace", headers={"Authorization": "Bearer other-test"})
        other.raise_for_status()
        assert other.json()["entries"] == []
