import json
from pathlib import Path

from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda

from lol_agent.app.api import create_app
from lol_agent.features.review.service import Service
from lol_agent.core.config import ContextConfig, Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Review
from lol_agent.security.identity import thread_key
from lol_agent.features.review.context import SUMMARY_CHAR_BUDGET, prompt_context


def test_summary_reaches_model_and_older_turns_remain_traceable(tmp_path):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS":
                                  '{"context-owner":"owner-token","context-other":"other-token"}'})
    owner = {"Authorization": "Bearer owner-token"}
    other = {"Authorization": "Bearer other-token"}
    match = load_match(Path(__file__).parents[2] / "examples" / "cn-match.json")
    first = "最早一轮，15 分钟我差多少钱？" + "计算口径请保持一致。" * 16
    captured = []

    class AnsweringModel:
        def with_structured_output(self, schema, **kwargs):
            def respond(messages):
                captured.append(json.loads(messages[-1].content))
                return schema(text="该分钟个人经济领先 50 金币。", citations=["DEMO-CN-001@10m"])
            return RunnableLambda(respond)

    with TestClient(create_app(settings)) as http:
        service = http.app.state.service
        path = "/sessions/check-context"
        turns = []
        for index in range(4):
            response = http.post(f"{path}/review", headers=owner, json={
                "question": first if index == 0 else f"第 {index + 1} 轮，15 分钟我差多少钱？",
                "minute": 15, "match": match.model_dump(),
            })
            assert response.status_code == 200
            turns.append(response.json())

        service.chat = AnsweringModel()
        followup = http.post(f"{path}/review", headers=owner, json={"question": "那 10 分钟呢？", "minute": 10})
        assert followup.status_code == 200
        assert "DEMO-CN-001@10m" in followup.json()["answer"] and len(captured) == 1
        conversation = captured[0]["conversation"]
        assert len(conversation["recent_turns"]) == 3
        older = conversation["earlier_turns"][0]
        assert older["trace_id"] == turns[0]["trace_id"] and older["match_id"] == match.match_id
        assert older["question"] != first and older["facts"][0]["source"] == "DEMO-CN-001@15m"
        assert "-410" in older["facts"][0]["excerpt"]

        assert http.get(f"{path}/trace").status_code == 401
        trace_id = turns[0]["trace_id"]
        assert http.get(f"{path}/trace", headers=other, params={"trace_id": trace_id}).json()["entries"] == []
        response = http.get(f"{path}/trace", headers=owner, params={"trace_id": trace_id})
        assert response.headers["Cache-Control"] == "no-store"
        entry, = response.json()["entries"]
        assert entry["request"]["question"] == first and entry["result"]["answer"] == turns[0]["answer"]
        assert "DEMO-CN-001@15m" in entry["result"]["tools"][0]["sources"]
        assert [event["node"] for event in entry["result"]["nodes"]] == ["plan", "choose", "execute", "report"]
        page = http.get(f"{path}/trace", headers=owner, params={"limit": 2}).json()
        earlier = http.get(f"{path}/trace", headers=owner, params={"before": page["next_before"]}).json()
        assert len(page["entries"]) == 2 and len(earlier["entries"]) == 3
        assert {row["id"] for row in page["entries"]}.isdisjoint(row["id"] for row in earlier["entries"])

        key = thread_key("context-owner", "check-context")
        with service.memory.saver() as saver:
            values = saver.get_tuple({"configurable": {"thread_id": key}}).checkpoint["channel_values"]
        assert len(values["history"]) == 3 and len(values["history_summary"]) == 2
        service.forget_session("context-owner", "check-context")
        assert http.get(f"{path}/trace", headers=owner).json()["entries"] == []


def test_legacy_history_is_compacted_with_a_bounded_summary():
    history = [{"question": f"第 {i} 轮 " + "问" * 600, "answer": "答" * 1000} for i in range(20)]
    context = prompt_context({"history": history})
    assert len(context["recent_turns"]) == 3 and len(context["recent_turns"][0]["answer"]) == 850
    assert 0 < len(context["earlier_turns"]) < 17
    assert len(json.dumps(context["earlier_turns"], ensure_ascii=False)) <= SUMMARY_CHAR_BUDGET
    assert context["earlier_turns"][-1]["question"].startswith("第 16 轮")


def test_packet_is_persisted_before_final_model_and_removed_citations_are_rejected(tmp_path):
    svc = Service(Settings(tmp_path, context=ContextConfig(rag_tokens=0)))
    match = load_match(Path(__file__).parents[2] / "examples" / "cn-match.json")
    observed = []

    class Model:
        def with_structured_output(self, schema, **kwargs):
            def respond(messages):
                row = svc.session_trace("tester", "budget")["entries"][0]
                assert row["status"] == "running"
                packet = row["result"]["context_packet"]
                assert packet["sections"]["rag"]["dropped"]
                assert packet["sections"]["rag"]["used_tokens"] == 0
                assert row["result"]["task_note"]["task_state"]["status"] == "running"
                sources = json.loads(messages[-1].content)["sources"]
                assert set(sources) == {"DEMO-CN-001@15m"}
                observed.append(packet)
                return schema(text="This invented response must fall back.",
                              citations=[packet["sections"]["rag"]["dropped"][0]["ref"]])
            return RunnableLambda(respond)

    svc.chat = Model()
    outcome = svc.run("tester", "budget", Review(question="15 分钟经济差？", match=match, minute=15,
                                                 plan=["lane_gold", "search_notes"]))
    result = svc.session_trace("tester", "budget", trace_id=outcome["trace_id"])["entries"][0]["result"]
    assert len(observed) == 1 and result["context_packet"] == observed[0]
    assert "invented" not in outcome["answer"] and "DEMO-CN-001@15m" in outcome["answer"]
    assert result["task_note"]["task_state"]["attempted_steps"] == ["lane_gold", "search_notes"]


def test_required_budget_overflow_uses_deterministic_answer(tmp_path):
    svc = Service(Settings(tmp_path, context=ContextConfig(system_tokens=1)))
    svc.chat = object()
    match = load_match(Path(__file__).parents[2] / "examples" / "cn-match.json")
    outcome = svc.run("tester", "blocked", Review(question="15 分钟经济差？", match=match, minute=15))
    result = svc.session_trace("tester", "blocked")["entries"][0]["result"]
    assert result["context_packet"]["skip_reason"] == "system_over_budget"
    assert "DEMO-CN-001@15m" in outcome["answer"]
