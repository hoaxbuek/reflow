from collections import Counter
from time import monotonic
from uuid import uuid4

import httpx

from lol_agent.features.replay.models import ReplayInput, replay_evidence
from lol_agent.domain.review import Match
from lol_agent.domain.swings import analyze, event_payload
from lol_agent.features.replay.vision import assess_replay
from lol_agent.observability.events import emit


def analyze_replay_file(match: Match) -> dict:
    swings = analyze(match, "auto")
    events = sorted(match.key_events, key=lambda event: event.timestamp_ms)
    trace_id = uuid4().hex
    result = {
        "trace_id": trace_id,
        "match_id": match.match_id,
        "server": match.server,
        "minute_count": len(match.frames),
        "snapshot_count": len(match.gold_points),
        "event_counts": dict(Counter(event.kind for event in events)),
        "swings": {k: v for k, v in swings.items() if k != "text"},
        "source": f"{match.match_id}@gold-timeline",
    }
    if "error" in swings or not swings["largest_event_details"]:
        result["sample_events"] = [event_payload(match, event) for event in events[:8]]
    emit("replay_file_analysis", trace_id=trace_id, snapshots=len(match.gold_points), events=len(events))
    return result


def analyze_clip(request: ReplayInput, model, reasoner=None) -> dict:
    started = monotonic()
    trace_id = uuid4().hex
    evidence = replay_evidence(request)
    assessment = None
    frame_observations = []
    status = "model_unconfigured"
    notice = "视觉模型尚未配置。请在服务端设置 LOL_VISION_MODEL。"
    if model is not None:
        try:
            assessment = assess_replay(model, request, evidence, reasoner).model_dump()
            # 二次总结可能按短片原始问题过滤掉冷却/兵线读数，逐帧观察一并落库供第 M 分钟账本检索。
            frame_observations = [
                {"game_ms": frame["game_ms"], "observations": list(frame["visual_observations"])}
                for frame in evidence["frames"] if frame.get("visual_observations")
            ]
            status = "analyzed"
            notice = ""
        except Exception as exc:
            status = "model_failed"
            if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or type(exc).__name__ == "APITimeoutError":
                notice = "短片分析的模型请求超时。可以稍后重试，或换一段更短的短片。"
            else:
                notice = "这次未取得通过校验的画面分析。请检查视觉模型配置，或换一段画面清晰的短片。"
            emit("replay_model_error", trace_id=trace_id, error_type=type(exc).__name__)
    emit("replay", trace_id=trace_id, status=status, frames=len(request.frames),
         elapsed_ms=round((monotonic() - started) * 1000, 2))
    return {"trace_id": trace_id, "status": status, "notice": notice,
            "evidence": evidence, "assessment": assessment, "frame_observations": frame_observations}
