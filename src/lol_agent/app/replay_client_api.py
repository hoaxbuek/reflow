from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lol_agent.data_sources.cn.replay_client import ReplayClientError, connect_replay
from lol_agent.security.access import identity


router = APIRouter(prefix="/replay/client")


class ReplayPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_seconds: int = Field(ge=0, le=7200, strict=True)


class ReplayRecording(ReplayPosition):
    duration_seconds: int = Field(default=15, ge=5, le=30, strict=True)


@contextmanager
def _local_replay(request: Request, *, exclusive: bool = False):
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403, "请在运行游戏回放的电脑上打开本机 Reflow 页面。")
    try:
        with connect_replay(exclusive=exclusive) as client:
            yield client
    except ReplayClientError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.get("/status")
def status(request: Request, response: Response, user: str = Depends(identity)):
    with _local_replay(request) as client:
        playback = client.playback()
        response.headers["Cache-Control"] = "no-store"
        return {
            "time_seconds": playback["time"],
            "length_seconds": playback["length"],
            "recording": client.recording(),
        }


@router.post("/seek", status_code=204)
def seek(request: Request, payload: ReplayPosition, user: str = Depends(identity)):
    with _local_replay(request, exclusive=True) as client:
        client.seek(payload.start_seconds)
    return Response(status_code=204)


@router.post("/record")
def record(request: Request, payload: ReplayRecording, user: str = Depends(identity)):
    with _local_replay(request, exclusive=True) as client:
        directory = request.app.state.service.settings.data_dir / "replay-recordings"
        video = client.record(payload.start_seconds, payload.duration_seconds, directory)
        return Response(video, media_type="video/webm", headers={"Cache-Control": "no-store"})
