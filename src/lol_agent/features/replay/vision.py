import json
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints

from lol_agent.core.message import message_text, model_messages
from lol_agent.features.replay.models import ReplayInput
from lol_agent.domain.review import Input

PROMPT_DIR = Path(__file__).with_name("prompts")
PROMPT = (PROMPT_DIR / "replay.v1.md").read_text("utf-8")
EXTRACT_PROMPT = (PROMPT_DIR / "replay_frames.v1.md").read_text("utf-8")


class FrameReading(Input):
    frame_id: str
    observations: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = (
        Field(max_length=5)
    )
    limitations: str = Field(max_length=240)


class ClipReadings(Input):
    frames: list[FrameReading] = Field(max_length=10)


class Observation(Input):
    text: str = Field(min_length=1, max_length=420)
    frame_ids: list[str] = Field(min_length=1, max_length=4)
    timeline_ids: list[str] = Field(default_factory=list, max_length=5)


class ReplayAssessment(Input):
    observations: list[Observation] = Field(max_length=4)
    suggestion: str = Field(max_length=350)
    limitations: str = Field(min_length=1, max_length=350)


def _response_json(response):
    text = message_text(response).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("回放模型未返回 JSON 对象")
    return text[start:end + 1]


def _frame_content(request: ReplayInput, frames: list[dict]) -> list[dict]:
    content = []
    for source, frame in zip(frames, request.frames, strict=True):
        content.extend([
            {"type": "text", "text": json.dumps(source, ensure_ascii=False)},
            {"type": "image", "base64": frame.jpeg_base64.get_secret_value(), "mime_type": "image/jpeg"},
        ])
    return content


def _attach_frame_readings(model, request: ReplayInput, frames: list[dict]):
    content = [{"type": "text", "text": json.dumps({"question": request.question}, ensure_ascii=False)}]
    content.extend(_frame_content(request, frames))
    response = model.invoke(model_messages(EXTRACT_PROMPT, content))
    readings = ClipReadings.model_validate_json(_response_json(response)).frames
    by_id = {reading.frame_id: reading for reading in readings}
    if len(by_id) != len(readings) or not {frame["id"] for frame in frames}.issuperset(by_id):
        raise ValueError("画面识别引用了无效或重复的截图")
    for frame in frames:
        reading = by_id.get(frame["id"])
        frame["visual_observations"] = reading.observations if reading else []
        frame["visual_limitations"] = reading.limitations if reading else "该帧未取得识别结果。"


def assess_replay(model, request: ReplayInput, evidence: dict, reasoner=None):
    frames = evidence["frames"]
    frame_ids = {source["id"] for source in frames}
    if reasoner is not None:
        _attach_frame_readings(model, request, frames)
        frame_ids = {source["id"] for source in frames if source["visual_observations"]}
        if not frame_ids:
            return ReplayAssessment(observations=[], suggestion="", limitations="截图中没有提取到可核对的画面信息。")

    content = [{"type": "text", "text": json.dumps(
        {"question": request.question, "evidence": evidence}, ensure_ascii=False)}]
    if reasoner is None:
        content.extend(_frame_content(request, frames))
        reasoner = model
    response = reasoner.invoke(model_messages(PROMPT, content))
    result = ReplayAssessment.model_validate_json(_response_json(response))

    timeline_ids = {source["id"] for source in evidence["events"] + evidence["gold"]}
    for item in result.observations:
        if not frame_ids.issuperset(item.frame_ids) or not timeline_ids.issuperset(item.timeline_ids):
            raise ValueError("回放结论引用了不可用的证据")
    return result
