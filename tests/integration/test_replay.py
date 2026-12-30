import json
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from lol_agent.app.api import create_app
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.data_sources.cn.replay_client import ReplayClient, ReplayClientError
from lol_agent.domain.review import Match
from lol_agent.llm import provider


def test_client_replay_workflow_without_lcu(tmp_path, monkeypatch):
    playback = {"time": 120, "length": 400, "paused": True, "speed": 2, "seeking": False}
    capture = b"\x1a\x45\xdf\xa3test-webm"
    commands = []
    connections = []
    recording = False

    def reply(request):
        nonlocal recording
        assert request.url.host == "127.0.0.1"
        if request.method == "GET":
            data = playback if request.url.path == "/replay/playback" else {"recording": recording}
            return httpx.Response(200, json=data)
        payload = json.loads(request.content)
        commands.append((request.url.path, payload))
        if request.url.path == "/replay/recording":
            output = Path(payload["path"])
            assert output.parent == tmp_path / "replay-recordings"
            assert (payload["startTime"], payload["endTime"], payload["codec"]) == (300, 315, "webm")
            (output / "Game capture.webm").write_bytes(capture)
        return httpx.Response(204)

    @contextmanager
    def connect(*, exclusive):
        connections.append(exclusive)
        with httpx.Client(base_url="https://127.0.0.1:2999", transport=httpx.MockTransport(reply)) as http:
            yield ReplayClient(http)

    monkeypatch.setattr("lol_agent.app.replay_client_api.connect_replay", connect)
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"a":"test-replay-token"}'})
    headers = {"Authorization": "Bearer test-replay-token"}
    with TestClient(create_app(settings), client=("127.0.0.1", 12345)) as client:
        assert client.get("/replay/client/status").status_code == 401
        status = client.get("/replay/client/status", headers=headers)
        assert status.json() == {"time_seconds": 120, "length_seconds": 400, "recording": False}
        seek = client.post("/replay/client/seek", headers=headers, json={"start_seconds": 300})
        assert seek.status_code == 204
        assert commands.pop() == ("/replay/playback", {"time": 300, "paused": True})

        def record(start):
            return client.post("/replay/client/record", headers=headers, json={"start_seconds": start})

        assert record(398).status_code == 422
        recording = True
        assert record(300).status_code == 409
        assert not commands
        recording = False
        clip = record(300)
        assert clip.content == capture and clip.headers["content-type"] == "video/webm"
        assert commands[0] == ("/replay/playback", {"paused": False, "speed": 1})
        assert commands[-1] == ("/replay/playback", {"time": 120, "paused": True, "speed": 2})
        assert not list((tmp_path / "replay-recordings").iterdir())

    with TestClient(create_app(settings), client=("192.0.2.10", 12345)) as client:
        assert client.get("/replay/client/status", headers=headers).status_code == 403
    assert connections == [False, True, True, True, True]


def test_client_replay_stops_timed_out_capture_and_restores_playback(tmp_path, monkeypatch):
    times = iter((0, 0, 100))
    monkeypatch.setattr("lol_agent.data_sources.cn.replay_client.monotonic", lambda: next(times))
    monkeypatch.setattr("lol_agent.data_sources.cn.replay_client.sleep", lambda seconds: None)
    recording = False
    commands = []

    def reply(request):
        nonlocal recording
        if request.method == "GET":
            if request.url.path == "/replay/playback":
                return httpx.Response(200, json={"time": 120, "length": 400, "paused": True, "speed": 2})
            return httpx.Response(200, json={"recording": recording})
        payload = json.loads(request.content)
        commands.append(payload)
        if request.url.path == "/replay/recording":
            recording = payload["recording"]
        return httpx.Response(204)

    with httpx.Client(base_url="https://127.0.0.1:2999", transport=httpx.MockTransport(reply)) as http:
        with pytest.raises(ReplayClientError) as error:
            ReplayClient(http).record(300, 15, tmp_path)

    assert error.value.status == 504
    assert commands[-2:] == [{"recording": False}, {"time": 120, "paused": True, "speed": 2}]
    assert not list(tmp_path.iterdir())


class ScriptedVision:
    def __init__(self, valid):
        self.valid = valid

    def invoke(self, messages):
        content = messages[-1].content
        image_blocks = [block for block in content if block["type"] == "image"]
        assert len(image_blocks) == 2
        assert image_blocks[0]["mime_type"] == "image/jpeg"
        evidence = json.loads(content[0]["text"])["evidence"]
        assert evidence["frames"][0]["game_ms"] == 300_050
        assert evidence["events"][0]["killer_id"] == 1
        return AIMessage(content=json.dumps({
            "observations": [{"text": "画面观察", "frame_ids": ["frame-1" if self.valid else "frame-99"],
                              "timeline_ids": ["event-1"]}],
            "suggestion": "核对队友位置。",
            "limitations": "画面未覆盖技能栏。",
        }, ensure_ascii=False))


def make_payload():
    player = {"participantId": 1, "teamId": 100, "championId": 103}
    game = {"gameId": 42, "participants": [player, {"participantId": 6, "teamId": 200, "championId": 157}]}
    frames = [
        {"timestamp": 240_000, "participantFrames": {"1": {"totalGold": 1000}, "6": {"totalGold": 1200}}},
        {"timestamp": 300_000, "participantFrames": {"1": {"totalGold": 1200}, "6": {"totalGold": 1300}}},
        {"timestamp": 360_000, "participantFrames": {"1": {"totalGold": 1800}, "6": {"totalGold": 1600}},
         "events": [{"type": "CHAMPION_KILL", "timestamp": 300_100, "killerId": 1, "victimId": 6,
                     "assistingParticipantIds": [2], "position": {"x": 5, "y": 9}}]},
    ]
    match = review_match(game, player, frames, opponent_id=6, allow_solo=True)
    return {"match": match.model_dump(), "question": "这波怎么打？", "start_ms": 300_000, "duration_ms": 12_000,
            "frames": [{"offset_ms": 50, "jpeg_base64": "/9j/2Q=="}, {"offset_ms": 7000, "jpeg_base64": "/9j/2Q=="}]}


@pytest.mark.parametrize(("model", "expected"), [
    (None, "model_unconfigured"),
    (ScriptedVision(True), "analyzed"),
    (ScriptedVision(False), "model_failed"),
])
def test_replay_analysis_http(tmp_path, model, expected):
    headers = {"Authorization": "Bearer test-replay-token"}
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"a":"test-replay-token"}'})
    with TestClient(create_app(settings)) as client:
        client.app.state.vision = model
        response = client.post("/replay/analyze", headers=headers, json=make_payload())
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == expected
    assert result["evidence"]["events"][0]["victim_id"] == 6
    assert result["evidence"]["events"][0]["assisting_ids"] == [2]
    assert result["evidence"]["participants"][0]["is_player"]
    assert [point["timestamp_ms"] for point in result["evidence"]["gold"]] == [240_000, 300_000, 360_000]
    assert "jpeg_base64" not in response.text and "frame-99" not in response.text
    if expected == "analyzed":
        assert result["assessment"]["observations"][0]["frame_ids"] == ["frame-1"]
    else:
        assert result["assessment"] is None


def test_replay_http_rejects_unauthorized_and_out_of_range_frames(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_API_TOKENS", '{"a":"test-replay-token"}')
    with TestClient(create_app(Settings(tmp_path))) as client:
        assert client.get("/replay.js").status_code == 200
        payload = make_payload()
        assert client.post("/replay/analyze", json=payload).status_code == 401
        payload["frames"][-1]["offset_ms"] = payload["duration_ms"]
        response = client.post("/replay/analyze", headers={"Authorization": "Bearer test-replay-token"}, json=payload)
        assert response.status_code == 422


def test_rofl_drop_analyzes_local_timeline(tmp_path, monkeypatch):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS":
                                  '{"rofl-owner":"test-replay-token","rofl-guest":"other-replay-token"}'})
    match = Match.model_validate(make_payload()["match"]).model_copy(update={"server": "HN1"})
    calls = []

    def load(config, user, *, game_id, lockfile):
        calls.append((user, game_id))
        return match

    monkeypatch.setattr("lol_agent.app.api.load_review_match", load)
    with TestClient(create_app(settings)) as client:
        route = "/replay/file-analysis"
        headers = {"Authorization": "Bearer test-replay-token"}
        assert client.post(route, json={"filename": "HN1-42.rofl"}).status_code == 401
        assert client.post(route, headers=headers, json={"filename": "../HN1-42.rofl"}).status_code == 422
        response = client.post(route, headers=headers, json={"filename": "hn1-42.ROFL"})
        assert response.status_code == 200
        report = response.json()
        assert report["source"] == "42@gold-timeline" and report["minute_count"] == len(match.frames)
        assert report["event_counts"] == {"CHAMPION_KILL": 1}
        assert report["swings"]["largest"] == {
            "start_ms": 300_000, "end_ms": 360_000, "before": -100, "after": 200,
        }
        moment = report["swings"]["crossings"][0]["replay_clip"]
        assert moment["start_ms"] == 296_100
        assert moment["end_ms"] == 308_100
        assert moment["anchor_event"]["timestamp_ms"] == 300_100
        assert "只陈述画面能确认的部分" in moment["question"]
        assert client.post(route, headers=headers, json={"filename": "HN2-42.rofl"}).status_code == 409

        review = "/sessions/web-42/review"
        answered = client.post(f"{review}/stream", headers=headers, json={
            "question": "05:00–05:08 发生了什么？", "replay_refs": [report["replay_ref"]],
        })
        events = [json.loads(line[6:]) for line in answered.text.splitlines() if line.startswith("data: ")]
        answer = next(event["result"] for event in events if event["type"] == "done")
        assert answer["evidence"][0]["tool"] == "replay_timeline"
        assert answer["evidence"][0]["key_events"][0]["timestamp_ms"] == 300_100
        assert "42@replay-300000-308000" in answer["answer"]

        untrusted_match = {**report["match"], "key_events": []}
        filtered = client.post(review, headers=headers, json={
            "question": "05:00 到 05:08 有哪些英雄击杀？",
            "replay_refs": [report["replay_ref"]], "match": untrusted_match,
        }).json()
        assert filtered["evidence"][0]["tool"] == "list_match_events"
        assert filtered["evidence"][0]["events"][0]["timestamp_ms"] == 300_100

        followup = client.post(review, headers=headers, json={"question": "那6分钟经济呢？"}).json()
        assert "累计金币为 1,800" in followup["answer"]
        rediscovered = client.post(
            review, headers=headers, json={"question": "这场有哪些反超？", "match": report["match"]}
        ).json()
        assert "领先方变化 1 次" in rediscovered["answer"]
        foreign = client.post(review, headers={"Authorization": "Bearer other-replay-token"},
                              json={"question": "05:00 发生了什么？", "replay_refs": [report["replay_ref"]]})
        assert foreign.status_code == 422
        trace_id = foreign.headers["X-Trace-Id"]
        foreign_trace = client.get("/sessions/web-42/trace", params={"trace_id": trace_id},
                                   headers={"Authorization": "Bearer other-replay-token"}).raise_for_status().json()
        assert foreign_trace["entries"][0]["status"] == "rejected"
        assert foreign_trace["entries"][0]["result"] == {"reason": "invalid_replay"}
        rejected = client.post(f"{review}/stream", headers=headers, json={
            "question": "05:00 发生了什么？", "replay_refs": ["0" * 32],
        })
        events = [json.loads(line[6:]) for line in rejected.text.splitlines() if line.startswith("data: ")]
        assert events[-1]["status"] == 422 and events[-1]["trace_id"]
        trace = client.get("/sessions/web-42/trace", headers=headers,
                           params={"trace_id": events[-1]["trace_id"]}).raise_for_status().json()
        assert trace["entries"][0]["result"] == {"reason": "invalid_replay"}

        selected = {**report["match"], "comparison_id": 7, "opponent_champion_id": 99, "key_events": []}
        selected["frames"] = [dict(frame, opponent_gold=1050) if frame["minute"] == 5 else frame
                              for frame in report["match"]["frames"]]
        for refs in ([], [report["replay_ref"]]):
            answer = client.post(review, headers=headers, json={
                "question": "5 分钟经济差多少？", "match": selected, "replay_refs": refs,
            }).raise_for_status().json()
            evidence = answer["evidence"][0]
            assert "对位经济差 +150" in evidence["text"]
            assert evidence["key_events"][0]["timestamp_ms"] == 300_100
    assert calls == [("rofl-owner", "42"), ("rofl-owner", "42")]


def test_imported_replay_preserves_explicit_gold_scope(tmp_path):
    from contextlib import closing

    from lol_agent.domain.review import Review
    from lol_agent.features.review.service import Service

    match = Match(match_id="42", server="HN1", patch="16.22", frames=[
        {"minute": 10, "player_gold": 3000, "opponent_gold": 3300},
        {"minute": 11, "player_gold": 3500, "opponent_gold": 3400},
    ], gold_points=[
        {"timestamp_ms": 600000, "personal_delta": -300, "team_delta": -500},
        {"timestamp_ms": 660000, "personal_delta": 100, "team_delta": -600},
    ])
    with closing(Service(Settings(tmp_path))) as service:
        personal = Review(question="我个人是什么时候反超对位的？", match=match)
        base = service.run("player", "web-42", personal)
        service.remember_replay("player", match, "1" * 32)
        replay = service.run("player", "web-42", personal)
        team = service.run("player", "web-42", Review(question="全队什么时候反超？", match=match))
    assert "1 次领先方变化" in base["answer"]
    assert "对位经济差的领先方变化 1 次" in replay["answer"]
    assert "己方全队经济差的领先方变化 0 次" in team["answer"]


def test_chat_uses_visual_observations_only_in_their_time_window(tmp_path):
    settings = Settings.from_env(
        {"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"replay-vision":"test-replay-token"}'}
    )
    headers = {"Authorization": "Bearer test-replay-token"}
    with TestClient(create_app(settings)) as client:
        client.app.state.vision = ScriptedVision(True)
        analyzed = client.post("/replay/analyze", headers=headers, json=make_payload()).json()
        refs = [analyzed["replay_ref"]]
        same = client.post("/sessions/web-42/review", headers=headers,
                           json={"question": "05:00–05:08 画面里有什么？", "replay_refs": refs}).json()
        assert "画面观察" in same["answer"] and "42@clip-300000-312000" in same["answer"]
        other = client.post("/sessions/web-42/review", headers=headers,
                            json={"question": "06:00 的站位？", "replay_refs": refs}).json()
        assert "画面观察" not in other["answer"] and "visual_source" not in other["evidence"][0]
        match = {**make_payload()["match"], "comparison_id": 7, "opponent_champion_id": 99}
        new_comparison = client.post("/sessions/web-42/review", headers=headers, json={
            "question": "05:00–05:08 画面里有什么？", "match": match, "replay_refs": refs,
        }).raise_for_status().json()
        assert "visual_source" not in new_comparison["evidence"][0]
        assert new_comparison["evidence"][0]["key_events"][0]["timestamp_ms"] == 300_100


def test_vision_defaults_to_chat_model(tmp_path):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LLM_MODEL": "test-chat-model",
        "LLM_BASE_URL": "http://127.0.0.1:9/v1", "LLM_API_KEY": "test-key",
    })
    vision = provider.vision_provider(settings)
    assert vision is not None
    assert provider.replay_reasoner_provider(settings, vision) is vision


def test_replay_providers_bound_timeouts_and_disable_retries(tmp_path, monkeypatch):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "chat-model", "LOL_VISION_MODEL": "vision-model",
        "LOL_MODEL_TIMEOUT": "180",
    })
    calls = []

    def chat_model(name, *, settings, timeout, max_retries):
        calls.append((name, timeout, max_retries))
        return name

    monkeypatch.setattr(provider, "chat_provider", chat_model)
    vision = provider.vision_provider(settings)
    assert provider.replay_reasoner_provider(settings, vision) == "chat-model"
    assert calls == [("vision-model", 50, 0), ("chat-model", 50, 0)]


@pytest.mark.parametrize(("mode", "status", "summary_calls"), [
    ("valid", "analyzed", 1),
    ("invalid_frame", "model_failed", 0),
    ("unreadable", "analyzed", 0),
    ("missing_evidence", "model_failed", 1),
    ("timeout", "model_failed", 1),
])
def test_two_stage_replay_analysis(tmp_path, mode, status, summary_calls):
    vision_calls = []
    reasoner_calls = []
    payload = make_payload()
    payload["frames"] = [dict(payload["frames"][0], offset_ms=50 + i * 1000) for i in range(8)]

    class Extractor:
        def invoke(self, messages):
            vision_calls.append(messages)
            content = messages[-1].content
            assert json.loads(content[0]["text"])["question"] == payload["question"]
            readings = []
            for i, frame in enumerate(payload["frames"], start=1):
                source, image = content[i * 2 - 1:i * 2 + 1]
                assert json.loads(source["text"]) == {
                    "id": f"frame-{i}", "game_ms": 300_000 + frame["offset_ms"], "offset_ms": frame["offset_ms"],
                }
                assert image["type"] == "image" and image["base64"] == frame["jpeg_base64"]
                observations = ["角色位于河道入口" if i < 8 else "角色位于草丛外侧"]
                if mode == "unreadable" or (mode == "missing_evidence" and i == 1):
                    observations = []
                readings.append({"frame_id": "frame-99" if mode == "invalid_frame" and i == 1 else f"frame-{i}",
                                 "observations": observations, "limitations": "无法确认技能冷却状态。"})
            assert len(content) == 17
            return AIMessage(content=json.dumps({"frames": readings}, ensure_ascii=False))

    class Reasoner:
        def invoke(self, messages):
            reasoner_calls.append(messages)
            content = messages[-1].content
            assert len(content) == 1 and content[0]["type"] == "text"
            evidence = json.loads(content[0]["text"])["evidence"]
            assert evidence["frames"][-1]["visual_observations"] == ["角色位于草丛外侧"]
            assert evidence["frames"][-1]["visual_limitations"] == "无法确认技能冷却状态。"
            assert evidence["events"][0]["id"] == "event-1"
            if mode == "timeout":
                raise TimeoutError
            answer = json.dumps({
                "observations": [{"text": "角色先出现在河道入口，后出现在草丛外侧。",
                                  "frame_ids": ["frame-1", "frame-8"], "timeline_ids": ["event-1"]}],
                "suggestion": "核对队友位置。", "limitations": "连续动作仍需视频确认。",
            }, ensure_ascii=False)
            return AIMessage(content=f"```json\n{answer}\n```")

    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"a":"test-replay-token"}'})
    with TestClient(create_app(settings)) as client:
        client.app.state.vision = Extractor()
        client.app.state.replay_reasoner = Reasoner()
        response = client.post("/replay/analyze", headers={"Authorization": "Bearer test-replay-token"}, json=payload)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == status
    assert len(vision_calls) == 1 and len(reasoner_calls) == summary_calls
    assert "jpeg_base64" not in response.text and "frame-99" not in response.text
    if mode == "valid":
        assert result["assessment"]["observations"][0]["frame_ids"] == ["frame-1", "frame-8"]
    if mode == "unreadable":
        assert result["assessment"]["observations"] == []
    if mode == "timeout":
        assert "超时" in result["notice"] and result["evidence"]["events"][0]["id"] == "event-1"
