from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings


def test_citations_keep_the_original_excerpt_and_are_owner_scoped(tmp_path):
    settings = Settings.from_env(
        {
            "LOL_DATA_DIR": str(tmp_path),
            "LOL_API_TOKENS": '{"cite-owner":"cite-owner-token","cite-other":"cite-other-token"}',
        }
    )
    headers = {"Authorization": "Bearer cite-owner-token"}
    others = {"Authorization": "Bearer cite-other-token"}
    question = "回城到回线之间的实际漏刀怎么数？"
    with TestClient(create_app(settings)) as client:
        session = "/sessions/long-guide"
        response = client.post(
            f"{session}/review", headers=headers, json={"question": question, "plan": ["search_notes"]}
        )
        assert response.status_code == 200, response.text
        result = response.json()
        first = result["citations"][0]
        assert first["id"] == "review/long/wave-recall/3-0"
        assert first["text"].startswith("第三波回线后算实际漏了几刀")
        assert first["source"] == "https://mobalytics.gg/lol/guides/wave-management"
        assert f"[{first['id']} · {first['source']}]" in result["answer"]

        client.app.state.service.notes.clear()
        params = {"trace_id": result["trace_id"]}
        stored = client.get(f"{session}/trace", params=params, headers=headers).json()["entries"][0]
        assert stored["request"]["question"] == question
        assert stored["result"]["citations"] == result["citations"]
        assert stored["result"]["tools"][0]["retrieval"]["query"] == question
        assert client.get(f"{session}/trace", params=params, headers=others).json()["entries"] == []
