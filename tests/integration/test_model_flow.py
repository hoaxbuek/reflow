import asyncio
import json
from dataclasses import replace
from threading import Event

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from lol_agent.app.api import create_app
from lol_agent.features.review.service import Service
from lol_agent.config.settings import Settings
from lol_agent.core.agent import Agent
from lol_agent.core.message import Message
from lol_agent.domain.review import Match, PlayerPerformance, Review
from lol_agent.llm.provider import providers


class ScriptedChat:
    """Deterministic model double for plan, function call, observation, and answer."""

    def with_structured_output(self, schema, **kwargs):
        responses = {
            "ReviewPlan": {"steps": ["search_notes", "lane_gold"]},
            "NextStep": {"action": "finish"},
            "Interpretation": {"text": "可按同一分钟的数据比较。", "citations": ["review/gold"]},
        }
        return RunnableLambda(lambda _: schema.model_validate(responses[schema.__name__]))

    def stream(self, messages):
        yield AIMessageChunk(content=["可按", {"type": "text", "text": "同一"}])
        yield AIMessageChunk(content=[{"type": "reasoning", "text": "内部推理"},
                                     {"type": "text", "text": "分钟的数据比较。 [review/gold]"}])

    def bind_tools(self, tools, tool_choice):
        assert [t.name for t in tools] == [tool_choice]

        def call(messages):
            assert all(isinstance(message, Message) for message in messages)
            assert [message.type for message in messages] == ["system", "human"]
            return AIMessage(content="", tool_calls=[
                {"id": "call1", "name": "search_notes", "args": {"query": "对位经济差"}}])

        return RunnableLambda(call)


class CountingChat(ScriptedChat):
    def __init__(self):
        self.structured_calls = 0
        self.tool_calls = 0
        self.stream_calls = 0

    def with_structured_output(self, schema, **kwargs):
        self.structured_calls += 1
        return super().with_structured_output(schema, **kwargs)

    def bind_tools(self, tools, tool_choice):
        self.tool_calls += 1
        return super().bind_tools(tools, tool_choice)

    def stream(self, messages):
        self.stream_calls += 1
        return super().stream(messages)


def test_clear_role_request_uses_one_model_call(tmp_path):
    class ValidRoleChat(CountingChat):
        def stream(self, messages):
            self.stream_calls += 1
            yield AIMessageChunk(content="按视野覆盖与团队下一步核对。 [role/utility/vision-score]")

    service = Service(Settings(tmp_path))
    chat = ValidRoleChat()
    service.chat = chat
    match = Match(
        match_id="ONE-CALL", server="HN1", patch="general", frames=[],
        player_position="UTILITY", opponent_position="UTILITY",
        player_performance=PlayerPerformance(vision_score=84),
        opponent_performance=PlayerPerformance(vision_score=56),
    )
    result = service.run(
        "a", "one-call", Review(question="这局辅助视野怎么提升？", match=match),
        on_token=lambda _: None,
    )
    assert result["evidence"][0]["tool"] == "search_notes"
    assert "按视野覆盖与团队下一步核对" in result["answer"]
    assert chat.stream_calls == 1
    assert chat.structured_calls == 0
    assert chat.tool_calls == 0


def test_ambiguous_request_keeps_model_orchestration(tmp_path):
    service = Service(Settings(tmp_path))
    chat = CountingChat()
    service.chat = chat
    service.run("a", "model-orchestration", Review(question="怎么计算？"), on_token=lambda _: None)
    assert chat.stream_calls == 1
    assert chat.structured_calls == 2
    assert chat.tool_calls == 1


def test_model_plans_calls_observes_and_cites(tmp_path):
    service: Agent = Service(Settings(tmp_path))
    service.chat = ScriptedChat()
    result = service.run("a", "s", Review(question="怎么计算？"))
    assert result["steps"] == 1
    assert result["evidence"][0]["tool"] == "search_notes"
    assert "可按同一分钟的数据比较。 [review/gold]" in result["answer"]
    assert "对位经济差等于" not in result["answer"]
    assert [item["id"] for item in result["citations"]] == ["review/gold"]


def test_streaming_answer_retries_after_invalid_citation(tmp_path):
    valid = "本局经济需要结合回合核对。 [review/gold]"

    class FlakyChat(ScriptedChat):
        def __init__(self):
            self.calls = 0

        def stream(self, messages):
            self.calls += 1
            yield AIMessageChunk(content="错误引用 [not-a-source]" if self.calls == 1 else valid)

    chat = FlakyChat()
    service = Service(Settings(tmp_path))
    service.chat = chat
    tokens = []
    result = service.run(
        "a", "retry-stream", Review(question="经济怎么理解？", plan=["search_notes"]),
        on_token=tokens.append,
    )

    assert chat.calls == 2
    assert tokens == [valid]
    assert result["answer"] == valid
    assert "not-a-source" not in result["answer"]


def test_structured_answer_retries_after_invalid_citation(tmp_path):
    class FlakyStructuredChat(ScriptedChat):
        def __init__(self):
            self.calls = 0

        def with_structured_output(self, schema, **kwargs):
            if schema.__name__ == "Interpretation":
                self.calls += 1
                if self.calls == 1:
                    return RunnableLambda(lambda _: schema(text="错误引用 [not-a-source]", citations=["review/gold"]))
                return RunnableLambda(lambda _: schema(text="按同一口径核对。", citations=["review/gold"]))
            return super().with_structured_output(schema, **kwargs)

    chat = FlakyStructuredChat()
    service = Service(Settings(tmp_path))
    service.chat = chat
    result = service.run("a", "retry-structured", Review(question="经济怎么理解？", plan=["search_notes"]))

    assert chat.calls == 2
    assert "按同一口径核对" in result["answer"]
    assert "not-a-source" not in result["answer"]


def test_structured_answer_rejects_unknown_inline_citation(tmp_path):
    class InvalidInlineChat(ScriptedChat):
        def with_structured_output(self, schema, **kwargs):
            if schema.__name__ == "Interpretation":
                return RunnableLambda(lambda _: schema(text="声称存在证据 [unknown-source]", citations=["review/gold"]))
            return super().with_structured_output(schema, **kwargs)

    service = Service(Settings(tmp_path))
    service.chat = InvalidInlineChat()
    result = service.run("a", "invalid-inline", Review(question="怎么计算？"))
    assert "unknown-source" not in result["answer"]
    assert "不是模型回答" in result["answer"]
    assert "累计经济减去" in result["answer"]
    assert "review/gold" in {item["id"] for item in result["citations"]}


class FailingInterpretationChat(ScriptedChat):
    def with_structured_output(self, schema, **kwargs):
        if schema.__name__ == "Interpretation":
            return RunnableLambda(lambda _: (_ for _ in ()).throw(RuntimeError("model unavailable")))
        return super().with_structured_output(schema)


def test_model_failure_falls_back_to_deterministic_answer(tmp_path):
    service = Service(Settings(tmp_path))
    service.chat = FailingInterpretationChat()
    result = service.run("a", "fallback", Review(question="怎么计算？"))
    assert "对位经济差等于" in result["answer"]
    assert "累计经济减去" in result["answer"]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("value", ["12345 金币", "两千金币"])
def test_model_cannot_publish_an_unsupported_numeric_threshold(tmp_path, streaming, value):
    bad = f"只复盘单分钟经济差超过 {value} 的节点 [review/gold]。"

    class UnsupportedQuantityChat(ScriptedChat):
        def stream(self, messages):
            yield AIMessageChunk(content=bad)

        def with_structured_output(self, schema, **kwargs):
            if schema.__name__ == "Interpretation":
                return RunnableLambda(lambda _: schema(text=bad, citations=["review/gold"]))
            return super().with_structured_output(schema, **kwargs)

    service = Service(Settings(tmp_path))
    service.chat = UnsupportedQuantityChat()
    tokens = []
    result = service.run("quantities", "review", Review(question="怎么计算？"),
                         on_token=tokens.append if streaming else None)
    assert value not in result["answer"]
    assert "对位经济差等于" in result["answer"]
    assert "review/gold" in {item["id"] for item in result["citations"]}
    assert not tokens


def test_streaming_answer_retries_after_invented_threshold(tmp_path):
    class ThresholdChat(ScriptedChat):
        def __init__(self):
            self.calls = 0

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield AIMessageChunk(content="若10秒内未支援就是站位错误 [review/gold]")
            else:
                yield AIMessageChunk(content="复活后首次接团先看队友是否到位 [review/gold]")

    chat = ThresholdChat()
    service = Service(Settings(tmp_path))
    service.chat = chat
    result = service.run("a", "retry-threshold", Review(question="对位经济差怎么理解？", plan=["search_notes"]),
                         on_token=lambda _: None)

    assert chat.calls == 2
    assert "10秒" not in result["answer"]
    assert "队友是否到位" in result["answer"]


def test_kb_tree_reroute_switches_collection_on_second_round(tmp_path):
    """首查未选子库 → 路由 Agent 从 kb_tree 换分支（signatures）带新查询重查。"""

    class RouteChat(ScriptedChat):
        def __init__(self):
            self.structured = []

        def with_structured_output(self, schema, **kwargs):
            self.structured.append(schema.__name__)
            if schema.__name__ == "NextStep":
                return RunnableLambda(lambda _: schema.model_validate({
                    "action": "search_notes", "collection": "signatures", "query": "连续阵亡怎么分析"}))
            return super().with_structured_output(schema, **kwargs)

    service = Service(Settings(tmp_path))
    chat = RouteChat()
    service.chat = chat
    result = service.run("a", "kb-reroute", Review(question="怎么计算？"))

    assert "NextStep" in chat.structured
    search_evidence = [e for e in result["evidence"] if e["tool"] == "search_notes"]
    assert len(search_evidence) == 2
    assert search_evidence[-1]["retrieval"]["collection"] == "signatures"
    assert all(h["id"].startswith("ref/signature/") for h in search_evidence[-1]["hits"])


def test_streaming_interpretation_respects_the_same_length_limit(tmp_path):
    class LongChat(ScriptedChat):
        def stream(self, messages):
            yield AIMessageChunk(content="内容过长。" * 90 + " [review/gold]")

    service = Service(Settings(tmp_path))
    service.chat = LongChat()
    tokens = []
    result = service.run("length", "review", Review(question="怎么计算？"), on_token=tokens.append)
    assert "内容过长" not in result["answer"]
    assert "对位经济差等于" in result["answer"]
    assert not tokens



def test_openai_compatible_aliases(monkeypatch, tmp_path):
    monkeypatch.setenv("LOL_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("LOL_MODEL", raising=False)
    monkeypatch.delenv("LOL_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("LLM_MODEL", "alias-model")
    monkeypatch.setenv("LLM_API_KEY", "alias-test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    calls = []

    def fake_chat_model(model, **kwargs):
        calls.append((model, kwargs))
        return object()

    monkeypatch.setattr("lol_agent.llm.provider.init_chat_model", fake_chat_model)
    settings = Settings.load()
    providers(settings)
    assert settings.model == "alias-model"
    assert calls[0][0] == "openai:alias-model"
    assert calls[0][1]["api_key"] == "alias-test-key"
    assert calls[0][1]["base_url"] == "http://127.0.0.1:9/v1"

    monkeypatch.setenv("LOL_STREAM_USAGE", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "standard-test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:10/v1")
    providers(settings)
    assert calls[1][1]["api_key"] == "standard-test-key"
    assert calls[1][1]["base_url"] == "http://127.0.0.1:10/v1"
    assert calls[1][1]["stream_usage"] is True
    monkeypatch.setenv("LOL_MODEL", "")
    assert Settings.load().model == ""


def test_streaming_interpretation_tokens(tmp_path):
    service = Service(Settings(tmp_path))
    service.chat = ScriptedChat()
    tokens = []
    result = service.run("a", "stream-tokens", Review(question="怎么计算？"), on_token=tokens.append)
    assert tokens == ["可按同一分钟的数据比较。 [review/gold]"]
    assert result["answer"] == "可按同一分钟的数据比较。 [review/gold]"


def test_review_persists_model_usage_at_the_report_node(tmp_path):
    class MeasuredChat(BaseChatModel):
        @property
        def _llm_type(self):
            return "usage-test"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            message = AIMessage(
                content="可按同一分钟的数据比较。 [review/gold]",
                usage_metadata={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
            )
            return ChatResult(generations=[ChatGeneration(message=message)])

    service = Service(replace(Settings(tmp_path), input_price=1.0, output_price=2.0))
    service.chat = MeasuredChat()
    review = Review(question="对位经济差怎么计算？", plan=["search_notes"])
    result = service.run("usage-test", "report-usage", review, on_token=lambda _: None)
    usage = result["model_usage"]
    assert usage["calls"] == usage["calls_with_usage"] == usage["priced_calls"] == 1
    assert usage["input_tokens"] == 50 and usage["output_tokens"] == 10
    assert usage["estimated_cost"] == pytest.approx(0.00007)
    assert usage["model_calls"][0]["stage"] == "report"
    [entry] = service.session_trace("usage-test", "report-usage")["entries"]
    assert entry["result"]["model_usage"] == usage


@pytest.mark.parametrize("valid_citations", [True, False])
def test_streaming_review_http(tmp_path, monkeypatch, valid_citations):
    class UnverifiedChat(ScriptedChat):
        def stream(self, messages):
            yield AIMessage(content="可按同一分钟的数据比较。 [review/gold]")
            yield AIMessage(content=" 无法验证的结论 [unknown-source]")

    monkeypatch.setenv("LOL_API_TOKENS", '{"a":"test-token-a"}')
    with TestClient(create_app(Settings(tmp_path))) as client:
        client.app.state.service.chat = ScriptedChat() if valid_citations else UnverifiedChat()
        with client.stream("POST", "/sessions/sse/review/stream",
                           headers={"Authorization": "Bearer test-token-a"},
                           json={"question": "怎么计算？"}) as response:
            body = "".join(response.iter_text())
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        types = [event["type"] for event in events]
        assert types[0] == "start" and types[-1] == "done"
        assert set(types) <= {"start", "progress", "token", "reset_draft", "done"}
        if valid_citations:
            assert "".join(e["text"] for e in events if e["type"] == "token") == events[-1]["result"]["answer"]
            assert not any(e["type"] == "reset_draft" for e in events)
        else:
            assert any(e["type"] == "reset_draft" for e in events)
            draft = ""
            for event in events:
                if event["type"] == "token":
                    draft += event["text"]
                elif event["type"] == "reset_draft":
                    draft = ""
            assert draft == ""
            assert "unknown-source" not in body
            assert "对位经济差等于" in events[-1]["result"]["answer"]


def test_stream_releases_slot_when_first_event_cannot_be_sent(monkeypatch):
    from threading import BoundedSemaphore
    from types import SimpleNamespace

    from lol_agent.app import api
    from lol_agent.features.review.cancellation import ReviewCancelled

    slots = BoundedSemaphore(1)
    monkeypatch.setattr(api, "_stream_slots", slots)
    app = create_app()

    def run(*args, cancellation, **kwargs):
        assert cancellation.wait(5)
        raise ReviewCancelled()

    app.state.service = SimpleNamespace(run=run)
    endpoint = next(route.endpoint for route in app.routes
                    if getattr(route, "path", "").endswith("/review/stream"))

    async def exercise():
        async def receive():
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("peer disconnected")

        for _ in range(2):
            response = await endpoint("early", Review(question="查看经济"), "player")
            await asyncio.wait_for(response({}, receive, send), 5)
            assert await asyncio.to_thread(slots.acquire, timeout=5)
            slots.release()

    asyncio.run(exercise())


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_disconnect_cancels_model_stream_and_releases_session(tmp_path, monkeypatch, spec_version):
    user = f"cancel-test-{spec_version}"
    monkeypatch.setenv("LOL_API_TOKENS", json.dumps({user: "test-token-a"}))
    reading, release, closed, finished = Event(), Event(), Event(), Event()
    sent = []

    class SlowChat(ScriptedChat):
        def stream(self, messages):
            try:
                yield AIMessageChunk(content="部分文本")
                reading.set()
                assert release.wait(5)
                yield AIMessageChunk(content=" [review/gold]")
                pytest.fail("断开后不应继续读取模型流")
            finally:
                closed.set()

    async def exercise():
        app = create_app(Settings(tmp_path))
        async with app.router.lifespan_context(app):
            service = app.state.service
            service.chat = SlowChat()
            original_run = service.run

            def run(*args, **kwargs):
                try:
                    return original_run(*args, **kwargs)
                finally:
                    finished.set()

            monkeypatch.setattr(service, "run", run)
            body = json.dumps({"question": "怎么计算？", "plan": ["search_notes", "lane_gold"]}).encode()
            incoming = [{"type": "http.request", "body": body, "more_body": False}]

            async def receive():
                if incoming:
                    return incoming.pop()
                assert await asyncio.to_thread(reading.wait, 5)
                return {"type": "http.disconnect"}

            async def send(message):
                sent.append(message)

            path = "/sessions/sse-stop/review/stream"
            scope = {
                "type": "http", "asgi": {"version": "3.0", "spec_version": spec_version},
                "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
                "raw_path": path.encode(), "root_path": "", "query_string": b"",
                "headers": [(b"content-type", b"application/json"), (b"authorization", b"Bearer test-token-a")],
                "client": ("127.0.0.1", 40000), "server": ("127.0.0.1", 8000),
            }
            try:
                await asyncio.wait_for(app(scope, receive, send), 6)
                assert not finished.is_set()
            finally:
                release.set()
                assert await asyncio.to_thread(finished.wait, 5)
            assert closed.is_set()
            payload = b"".join(message.get("body", b"") for message in sent)
            assert b'"type": "start"' in payload and b'"type": "done"' not in payload
            [trace] = service.session_trace(user, "sse-stop")["entries"]
            assert trace["status"] == "cancelled"
            assert trace["result"]["task_note"]["task_state"]["status"] == "cancelled"
            service.chat = None
            assert original_run(user, "sse-stop", Review(question="怎么计算？"))["answer"]

    asyncio.run(exercise())
