import json
import sqlite3
from contextlib import closing

from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.domain.review import Match, Review
from lol_agent.features.review.service import Service
from lol_agent.memory.player_profile import PlayerProfile
from lol_agent.security.identity import user_key


PROFILE = {
    "preferred_position": "UTILITY",
    "answer_style": "brief",
    "recurring_issues": [{"summary": "下路回城前漏掉一波兵", "match_ids": ["HN-example-1", "HN-example-2"]}],
}


def test_web_player_profile_guides_new_sessions_and_respects_actual_position(tmp_path):
    config = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS":
                                '{"profile-user":"profile-owner-token","other-profile":"profile-other-token"}'})
    owner = {"Authorization": "Bearer profile-owner-token"}
    other = {"Authorization": "Bearer profile-other-token"}
    with TestClient(create_app(config)) as client:
        saved = client.put("/memory/profile", headers=owner, json=PROFILE)
        assert saved.status_code == 200, saved.text
        record = saved.json()
        assert record["profile"] == PROFILE and record["source"] == "user_confirmed" and record["updated_at"]
        assert client.get("/memory/profile", headers=other).json()["source"] is None
        wrong = {**PROFILE, "recurring_issues": [{"summary": "漏兵", "match_ids": ["same", "same"]}]}
        assert client.put("/memory/profile", headers=owner, json=wrong).status_code == 422
        assert client.get("/memory/profile", headers=owner).json() == record

        request = {"question": "什么时候去插眼比较安全？"}
        for session in ("profile-session-a", "profile-session-b"):
            response = client.post(f"/sessions/{session}/review", json=request, headers=owner).json()
            evidence = response["evidence"][0]
            assert evidence["retrieval"]["position"] == "UTILITY"
            assert evidence["retrieval"]["position_source"] == "player_profile"
            assert len(response["citations"]) == 1
        match = Match(match_id="TOP-TEST", server="HN1", patch="general", player_position="TOP", frames=[])
        actual = client.post("/sessions/profile-has-match/review", headers=owner,
                             json={**request, "match": match.model_dump()}).json()
        assert actual["evidence"][0]["retrieval"]["position"] == "TOP"
        assert "position_source" not in actual["evidence"][0]["retrieval"]
        assert client.delete("/memory/profile", headers=owner).status_code == 204
        assert client.get("/memory/profile", headers=owner).json()["profile"]["recurring_issues"] == []


def test_profile_survives_restart_and_is_supplied_as_context_not_evidence(tmp_path):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path)})
    owner = user_key("profile-context-user")
    setup = Service(settings)
    setup.memory.profiles.put(owner, PlayerProfile.model_validate(PROFILE))
    with closing(sqlite3.connect(setup.memory.path)) as db, db:
        db.execute("UPDATE facts SET updated_at='2000-01-01 00:00:00' WHERE user_key=?", (owner,))
    setup.memory.prune(1)

    restarted = Service(settings)

    class InspectChat:
        def with_structured_output(self, schema, **kwargs):
            def answer(messages):
                payload = json.loads(messages[-1].content)
                assert payload["player_profile"] == PROFILE
                assert all("player_profile" not in key for key in payload["sources"])
                return schema(text="先在安全窗口布置视野。", citations=[next(iter(payload["sources"]))])
            return RunnableLambda(answer)

    restarted.chat = InspectChat()
    result = restarted.run("profile-context-user", "new", Review(question="什么时候去插眼比较安全？"))
    assert "先在安全窗口布置视野" in result["answer"]
