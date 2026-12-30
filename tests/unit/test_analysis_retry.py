from langchain_core.messages import AIMessageChunk
from pydantic import ValidationError

from lol_agent.features.review.analysis import Interpretation, interpret


def _validation_error():
    try:
        Interpretation.model_validate({"text": "长" * 500, "citations": ["src-1"]})
    except ValidationError as exc:
        return exc
    raise AssertionError("expected ValidationError")


def test_non_stream_validation_error_retries_once_with_feedback():
    class Invoke:
        def __init__(self, outer):
            self.outer = outer

        def invoke(self, messages):
            self.outer.calls.append(messages)
            if len(self.outer.calls) == 1:
                raise _validation_error()
            return Interpretation(text="本局十分钟经济偏保守，先把回城前兵线推干净。[src-1]", citations=["src-1"])

    class FakeChat:
        def __init__(self):
            self.calls = []

        def with_structured_output(self, schema, method=None):
            assert schema is Interpretation
            return Invoke(self)

    chat = FakeChat()
    answer = interpret(chat, {
        "trace": "retry-validation",
        "request": {"question": "怎么复盘？"},
        "evidence": [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}],
    })

    assert len(chat.calls) == 2
    assert "420" in chat.calls[1][-1].content
    assert answer.startswith("本局十分钟经济偏保守")


def test_non_stream_persistent_invalid_schema_falls_back_without_raising():
    class BrokenInvoke:
        def __init__(self, outer):
            self.outer = outer

        def invoke(self, messages):
            self.outer.calls.append(messages)
            raise _validation_error()

    class FakeChat:
        def __init__(self):
            self.calls = []

        def with_structured_output(self, schema, method=None):
            return BrokenInvoke(self)

    chat = FakeChat()
    answer = interpret(chat, {
        "trace": "retry-fail",
        "request": {"question": "怎么复盘？"},
        "evidence": [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}],
    })

    assert answer == ""
    assert len(chat.calls) == 3


def test_stream_unsupported_quantity_feedback_names_offending_fact_and_hides_bad_draft():
    from langchain_core.messages import AIMessageChunk

    class FakeChat:
        def __init__(self):
            self.messages_seen = []
            self.drafts = [
                "本局伤害极高，提升了 99 秒且经济领先 50 金币。[src-1]",
                "本局十分钟经济 5000 金币，先把回城前兵线处理好。[src-1]",
            ]

        def stream(self, messages):
            self.messages_seen.append(messages)
            draft = self.drafts.pop(0)
            yield AIMessageChunk(content=draft)

    chat = FakeChat()
    tokens = []
    answer = interpret(chat, {
        "trace": "stream-quantity",
        "request": {"question": "这局经济怎么复盘？"},
        "evidence": [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}],
    }, on_token=tokens.append)

    assert answer == "本局十分钟经济 5000 金币，先把回城前兵线处理好。[src-1]"
    assert tokens == [answer]
    assert len(chat.messages_seen) == 2
    feedback_text = chat.messages_seen[1][-1].content
    assert "99" in feedback_text
    assert "260" in feedback_text
    assert all("99" not in token for token in tokens)


def test_stream_retry_includes_previous_draft_as_ai_message():
    drafts = [
        "本局十分钟经济 99999 金币。[src-1]",
        "本局十分钟经济 5000 金币，先把回城前兵线处理好。[src-1]",
    ]

    class FakeChat:
        def __init__(self):
            self.messages_seen = []

        def stream(self, messages):
            self.messages_seen.append(list(messages))
            yield AIMessageChunk(content=drafts.pop(0))

    chat = FakeChat()
    answer = interpret(chat, {
        "trace": "stream-ai-msg",
        "request": {"question": "这局经济怎么复盘？"},
        "evidence": [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}],
    }, on_token=lambda _: None)

    assert answer and len(chat.messages_seen) == 2
    assert [m.type for m in chat.messages_seen[1]] == ["system", "human", "ai", "human"]
    assert chat.messages_seen[1][2].content == "本局十分钟经济 99999 金币。[src-1]"


def test_structured_retries_keep_only_latest_draft_and_feedback():
    from lol_agent.features.review.analysis import Interpretation

    drafts = [
        Interpretation(text="本局十分钟经济 88888 金币。", citations=["src-1"]),
        Interpretation(text="本局十分钟经济 77777 金币。", citations=["src-1"]),
        Interpretation(text="本局十分钟经济 5000 金币，先把回城前兵线处理好。[src-1]", citations=["src-1"]),
    ]

    class FakeChat:
        def __init__(self):
            self.messages_seen = []

        def with_structured_output(self, schema, method=None):
            seen = self

            class Invoke:
                def invoke(self, messages):
                    seen.messages_seen.append(list(messages))
                    return drafts.pop(0)

            return Invoke()

    chat = FakeChat()
    answer = interpret(chat, {
        "trace": "structured-ai-msg",
        "request": {"question": "这局经济怎么复盘？"},
        "evidence": [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}],
    })

    assert answer and len(chat.messages_seen) == 3
    for seen in chat.messages_seen[1:]:
        assert [m.type for m in seen] == ["system", "human", "ai", "human"]
    assert chat.messages_seen[1][2].content == "本局十分钟经济 88888 金币。"
    assert chat.messages_seen[2][2].content == "本局十分钟经济 77777 金币。"
