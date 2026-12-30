import json

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.domain.review import Review
from lol_agent.features.review.analysis import interpret
from lol_agent.features.review.service import Service


def _state(question="这局经济怎么复盘？"):
    return {
        "trace": "seg-stream-test",
        "request": {"question": question},
        "evidence": [
            {"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}
        ],
    }


class ChunkChat:
    def __init__(self, drafts, *, chunk_size=9, checkpoints=None, closed_flags=None, completed_flags=None):
        self.drafts = list(drafts)
        self.chunk_size = chunk_size
        self.checkpoints = checkpoints
        self.closed_flags = closed_flags
        self.completed_flags = completed_flags
        self.messages_seen = []

    def stream(self, messages):
        self.messages_seen.append(list(messages))
        draft = self.drafts.pop(0)
        closed_flags = self.closed_flags
        completed_flags = self.completed_flags
        checkpoints = self.checkpoints
        idx = len(self.messages_seen) - 1
        if closed_flags is not None:
            closed_flags.append(False)
            completed_flags.append(False)
        try:
            for start in range(0, len(draft), self.chunk_size):
                yield AIMessageChunk(content=draft[start:start + self.chunk_size])
                if checkpoints is not None:
                    checkpoints.append((idx, start + self.chunk_size))
            if completed_flags is not None:
                completed_flags[idx] = True
        finally:
            if closed_flags is not None:
                closed_flags[idx] = True


def test_valid_multi_sentence_answer_pushes_incrementally_before_stream_ends():
    full = (
        "本局 10 分钟累计经济是 5000 金币。[src-1]\n"
        "先把回城前的兵线推干净再回城。[src-1]\n"
        "后续每分钟都对照同一口径核对经济。[src-1]"
    )
    pushed = []
    checkpoints = []

    class ProbeChat(ChunkChat):
        def stream(self, messages):
            self.messages_seen.append(list(messages))
            draft = self.drafts.pop(0)
            for start in range(0, len(draft), self.chunk_size):
                yield AIMessageChunk(content=draft[start:start + self.chunk_size])
                # 生成器仍挂起未结束时快照已推送 token 数，证明边收边发而非末尾一次性吐出。
                checkpoints.append((start + self.chunk_size, len(pushed)))

    chat = ProbeChat([full], chunk_size=5)
    answer = interpret(chat, _state(), on_token=pushed.append)

    assert answer == full
    assert "".join(pushed) == full
    assert len(pushed) >= 3, f"多句回答应多次增量回调，实际 {len(pushed)} 次"
    assert any(0 < count < len(pushed) for _, count in checkpoints[:-1]), checkpoints
    for token in pushed:
        assert token.count("[") == token.count("]")


def test_mid_draft_failure_resets_client_and_never_leaks_unverified_numbers():
    bad_tail = "第二句额外浪费了 999 秒且不应继续读取。[src-1]"
    good_retry = "本局 10 分钟累计经济为 5000 金币。[src-1]\n先核对回城前兵线再决定是否回城。[src-1]"
    closed_flags, completed_flags = [], []

    class TwoDraftChat:
        def __init__(self):
            self.calls = 0
            self.messages_seen = []

        def stream(self, messages):
            self.calls += 1
            self.messages_seen.append(list(messages))
            idx = self.calls - 1
            closed_flags.append(False)
            completed_flags.append(False)
            try:
                if idx == 0:
                    yield AIMessageChunk(content="本局 10 分钟累计经济是 5000 金币。[src-1]")
                    yield AIMessageChunk(content=bad_tail)
                    yield AIMessageChunk(content="这后半句永远不应被消费。")
                else:
                    for ch in good_retry:
                        yield AIMessageChunk(content=ch)
                completed_flags[idx] = True
            finally:
                closed_flags[idx] = True

    events = []
    chat = TwoDraftChat()
    answer = interpret(
        chat, _state(),
        on_token=lambda t: events.append({"type": "token", "text": t}),
        on_reset=lambda r: events.append({"type": "reset_draft", "reason": r}),
        on_progress=lambda s: events.append({"type": "progress", "stage": s}),
    )

    assert answer == good_retry
    assert closed_flags == [True, True]
    assert completed_flags == [False, True], "首稿句级失败应立即关闭模型流，不继续读取错稿尾巴"
    types = [e["type"] for e in events]
    first_reset = types.index("reset_draft")
    assert any(e["type"] == "token" for e in events[:first_reset]), "首句已核验通过应先推送"
    assert any(
        e.get("stage") == "retrying" for e in events[first_reset:] if e["type"] == "progress"
    ), events

    draft = ""
    for event in events:
        if event["type"] == "token":
            draft += event["text"]
        elif event["type"] == "reset_draft":
            draft = ""
    assert draft == answer
    pushed_texts = [e.get("text", "") for e in events if e["type"] == "token"]
    assert all("999" not in text and "不应" not in text for text in pushed_texts)
    assert "999" in chat.messages_seen[1][-1].content


def test_retries_exhausted_resets_draft_and_falls_back_deterministically(tmp_path):
    always_bad = (
        "本局 10 分钟累计经济是 5000 金币。[src-1]\n"
        "每分钟必须提前 888 秒站位。[src-1]"
    )

    class AlwaysBadChat:
        def __init__(self):
            self.calls = 0

        def stream(self, messages):
            self.calls += 1
            for piece in (always_bad[:28], always_bad[28:]):
                yield AIMessageChunk(content=piece)

    chat = AlwaysBadChat()
    service = Service(Settings(tmp_path))
    service.chat = chat
    events = []
    try:
        result = service.run(
            "u", "stream-fallback", Review(question="经济怎么计算？", plan=["search_notes"]),
            on_token=lambda t: events.append({"type": "token", "text": t}),
            on_reset=lambda r: events.append({"type": "reset_draft", "reason": r}),
            on_progress=lambda s: events.append({"type": "progress", "stage": s}),
        )
    finally:
        service.close()

    assert chat.calls == 3
    draft = ""
    for event in events:
        if event["type"] == "token":
            draft += event["text"]
        elif event["type"] == "reset_draft":
            draft = ""
    assert draft == "", "重试耗尽后草稿气泡必须被 reset_draft 清空"
    assert "888" not in result["answer"]
    assert "不是模型回答" in result["answer"]
    assert result["answer"]


def test_http_sse_progress_reset_and_done_protocol(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_API_TOKENS", '{"u":"sse-seg-token"}')
    good = "本局按同一口径核对经济。[review/gold]"

    class FlakyChat:
        def __init__(self):
            self.calls = 0

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield AIMessageChunk(content="先核对分钟口径。 [review/gold]")
                yield AIMessageChunk(content="编造 777 秒冷却 [review/gold]。")
            else:
                yield AIMessageChunk(content=good)

    with TestClient(create_app(Settings(tmp_path))) as client:
        client.app.state.service.chat = FlakyChat()
        with client.stream(
            "POST", "/sessions/seg-sse/review/stream",
            headers={"Authorization": "Bearer sse-seg-token"},
            json={"question": "对位经济差怎么理解？", "plan": ["search_notes"]},
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    stages = [e["stage"] for e in events if e["type"] == "progress"]
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    assert {"retrieving", "drafting", "verifying", "retrying"} <= set(stages), stages
    assert any(e["type"] == "reset_draft" for e in events)
    assert "777" not in body and "编造" not in body

    draft = ""
    for event in events:
        if event["type"] == "token":
            draft += event["text"]
        elif event["type"] == "reset_draft":
            draft = ""
    assert draft == events[-1]["result"]["answer"] == good
