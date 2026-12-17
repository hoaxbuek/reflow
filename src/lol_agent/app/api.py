import json
import logging
from asyncio import Queue, get_running_loop, wait_for
from contextlib import asynccontextmanager, closing
from pathlib import Path
from threading import BoundedSemaphore, Event, Thread

from anyio import create_task_group
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi import Path as RoutePath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from lol_agent.app.replay_client_api import router as replay_client_router
from lol_agent.data_sources.cn.timeline import load_review_match
from lol_agent.features.evaluation.jobs import HarnessBusy, HarnessManager, HarnessRequest
from lol_agent.features.replay.service import analyze_clip, analyze_replay_file
from lol_agent.features.review.cancellation import ReviewCancelled
from lol_agent.features.review.service import ReviewSourceError, Service, SessionConflict
from lol_agent.features.training.service import forget_training_goal, set_training_goal, training_progress
from lol_agent.features.trends.service import trend_series
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.features.replay.models import ReplayFileInput, ReplayInput
from lol_agent.domain.review import Decision, Review
from lol_agent.features.training.models import TrainingGoalRequest
from lol_agent.llm.provider import replay_reasoner_provider, vision_provider
from lol_agent.memory.player_profile import PlayerProfile, ProfileRecord
from lol_agent.observability.events import emit
from lol_agent.security.access import RateLimiter, identity, identity_poll
from lol_agent.security.identity import user_key


# Streaming reviews hold one worker thread each; bound them explicitly.
_stream_slots = BoundedSemaphore(8)


class ReviewStream(StreamingResponse):
    def __init__(self, content, cancellation: Event):
        self.cancellation = cancellation
        super().__init__(content, media_type="text/event-stream",
                         headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def __call__(self, scope, receive, send):
        # Watch for disconnects even while the worker has no output to send.
        try:
            async with create_task_group() as tasks:
                async def write():
                    try:
                        await self.stream_response(send)
                    except OSError:
                        pass
                    finally:
                        tasks.cancel_scope.cancel()

                tasks.start_soon(write)
                await self.listen_for_disconnect(receive)
                tasks.cancel_scope.cancel()
        finally:
            self.cancellation.set()


def create_app(settings: Settings | None = None):
    @asynccontextmanager
    async def lifespan(app):
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        with closing(Service(settings or Settings.load())) as service:
            app.state.service = service
            app.state.harness = HarnessManager(service.settings)
            app.state.vision = None
            app.state.replay_reasoner = None
            try:
                app.state.vision = vision_provider(service.settings)
                if app.state.vision is not None:
                    app.state.replay_reasoner = replay_reasoner_provider(service.settings, app.state.vision)
            except Exception as exc:
                emit("replay_model_setup_error", error_type=type(exc).__name__)
            yield

    api = FastAPI(title="国服对局复盘", version="0.1.0", lifespan=lifespan)
    api.state.rate_limiter = RateLimiter()

    @api.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse(status_code=422, content={"detail": "输入格式无效"})

    @api.get("/health")
    def health():
        return {"status": "ok"}

    @api.post("/replay/analyze")
    def replay_analysis(payload: ReplayInput, user: str = Depends(identity)):
        result = analyze_clip(payload, api.state.vision, api.state.replay_reasoner)
        if payload.match is not None and result["status"] == "analyzed":
            frame_times = {frame["id"]: frame["game_ms"] for frame in result["evidence"]["frames"]}
            assessment = result["assessment"]
            clip = {"start_ms": payload.start_ms, "end_ms": payload.start_ms + payload.duration_ms,
                    "limitations": assessment["limitations"],
                    "observations": [{"text": item["text"],
                                      "times": [time for ref in item["frame_ids"]
                                                if (time := frame_times.get(ref)) is not None]}
                                     for item in assessment["observations"]]}
            api.state.service.remember_replay(user, payload.match, result["trace_id"], clip)
            result["replay_ref"] = result["trace_id"]
        return result

    @api.post("/replay/file-analysis")
    def replay_file_analysis(payload: ReplayFileInput, user: str = Depends(identity)):
        try:
            match = load_review_match(api.state.service.settings, user, game_id=payload.game_id,
                                      lockfile=api.state.service.settings.lockfile)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        if match.server.casefold() != payload.platform.casefold():
            raise HTTPException(409, "回放文件的大区与客户端对局不一致。")
        result = analyze_replay_file(match)
        api.state.service.remember_replay(user, match, result["trace_id"])
        return {**result, "replay_ref": result["trace_id"], "match": match.model_dump()}

    @api.get("/harness/suites")
    def harness_suites(user: str = Depends(identity)):
        return {"suites": api.state.harness.suites()}

    @api.post("/harness/runs", status_code=202)
    def harness_run(payload: HarnessRequest, user: str = Depends(identity)):
        try:
            return api.state.harness.start(payload, user)
        except HarnessBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.get("/harness/runs/{run_id}")
    def harness_status(run_id: str = RoutePath(pattern=r"^[0-9a-f]{32}$"),
                       user: str = Depends(identity_poll)):
        try:
            return api.state.harness.get(run_id, user)
        except KeyError:
            raise HTTPException(404, "Harness 任务不存在") from None

    @api.get("/client/status")
    def client_status(user: str = Depends(identity)):
        try:
            with connect(api.state.service.settings.lockfile) as client:
                client.account()
            return {"connected": True, "source": "lcu"}
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.get("/client/matches")
    def recent_matches(limit: int = Query(default=10, ge=1, le=20), user: str = Depends(identity)):
        try:
            with connect(api.state.service.settings.lockfile) as client:
                account = client.account()
                matches = client.history(limit, puuid=account)
            return {"count": len(matches), "matches": matches, "source": "lcu"}
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.get("/client/matches/{game_id}")
    def client_match(game_id: int = RoutePath(gt=0), opponent_id: int | None = Query(default=None, gt=0),
                     user: str = Depends(identity)):
        try:
            match = load_review_match(api.state.service.settings, user,
                                      lockfile=api.state.service.settings.lockfile,
                                      opponent_id=opponent_id, game_id=str(game_id))
            return match.model_dump()
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.get("/trends")
    def trends(limit: int = Query(default=20, ge=1, le=20), user: str = Depends(identity)):
        try:
            return trend_series(api.state.service.settings, user, limit)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.get("/training/cs-goal")
    def training_goal_progress(response: Response, user: str = Depends(identity)):
        service = api.state.service
        response.headers["Cache-Control"] = "no-store"
        try:
            return training_progress(service.settings, service.memory, user)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.post("/training/cs-goal")
    def save_training_goal(payload: TrainingGoalRequest, user: str = Depends(identity)):
        service = api.state.service
        try:
            return set_training_goal(service.settings, service.memory, user, payload)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.delete("/training/cs-goal", status_code=204)
    def delete_training_goal(user: str = Depends(identity)):
        service = api.state.service
        try:
            forget_training_goal(service.settings, service.memory, user)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        return Response(status_code=204)

    # 新路径与旧路径等价，供网页和脚本按语义调用。
    @api.get("/training/goal")
    def training_goal_progress_alias(response: Response, user: str = Depends(identity)):
        return training_goal_progress(response, user)

    @api.post("/training/goal")
    def save_training_goal_alias(payload: TrainingGoalRequest, user: str = Depends(identity)):
        return save_training_goal(payload, user)

    @api.delete("/training/goal", status_code=204)
    def delete_training_goal_alias(user: str = Depends(identity)):
        return delete_training_goal(user)

    @api.get("/memory/profile", response_model=ProfileRecord)
    def get_player_profile(response: Response, user: str = Depends(identity)):
        response.headers["Cache-Control"] = "no-store"
        return api.state.service.memory.profiles.get(user_key(user))

    @api.put("/memory/profile", response_model=ProfileRecord)
    def save_player_profile(payload: PlayerProfile, response: Response, user: str = Depends(identity)):
        response.headers["Cache-Control"] = "no-store"
        return api.state.service.memory.profiles.put(user_key(user), payload)

    @api.delete("/memory/profile", status_code=204)
    def delete_player_profile(user: str = Depends(identity)):
        api.state.service.memory.profiles.forget(user_key(user))
        return Response(status_code=204)

    def run(user, session, payload):
        try:
            return api.state.service.run(user, session, payload)
        except SessionConflict as exc:
            headers = {"X-Trace-Id": exc.trace_id} if exc.trace_id else None
            raise HTTPException(409, str(exc), headers=headers) from exc
        except ReviewSourceError as exc:
            headers = {"X-Trace-Id": exc.trace_id} if exc.trace_id else None
            raise HTTPException(exc.status_code, str(exc), headers=headers) from exc
        except ValueError as exc:
            logging.getLogger(__name__).warning("无效的复盘请求：%s", exc)
            raise HTTPException(422, "无效的会话或参数") from exc

    @api.post("/sessions/{session}/review")
    def review(session: str, payload: Review, user: str = Depends(identity)):
        return run(user, session, payload)

    @api.post("/sessions/{session}/review/stream")
    async def review_stream(session: str, payload: Review, user: str = Depends(identity)):
        service = api.state.service
        cancellation = Event()
        loop = get_running_loop()
        events = Queue()

        def publish(event):
            if not cancellation.is_set():
                loop.call_soon_threadsafe(events.put_nowait, event)

        def work():
            try:
                result = service.run(
                    user, session, payload,
                    on_token=lambda text: publish({"type": "token", "text": text}),
                    cancellation=cancellation,
                )
                publish({"type": "done", "result": result})
            except ReviewCancelled:
                return
            except SessionConflict as exc:
                publish({"type": "error", "status": 409, "message": str(exc), "trace_id": exc.trace_id})
            except ReviewSourceError as exc:
                publish({"type": "error", "status": exc.status_code, "message": str(exc), "trace_id": exc.trace_id})
            except ValueError:
                publish({"type": "error", "status": 422, "message": "无效的会话或参数"})
            except Exception:
                logging.exception("Streaming review failed")
                publish({"type": "error", "status": 500, "message": "分析暂时不可用，请稍后重试"})
            finally:
                _stream_slots.release()

        async def generate():
            def encode(event):
                return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

            yield encode({"type": "start"})
            while True:
                try:
                    event = await wait_for(events.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield encode(event)
                if event["type"] in {"done", "error"}:
                    break

        response = ReviewStream(generate(), cancellation)
        if not _stream_slots.acquire(blocking=False):
            raise HTTPException(429, "同时进行的复盘请求过多，请稍后重试")
        try:
            Thread(target=work, daemon=True).start()
        except BaseException:
            _stream_slots.release()
            raise
        return response

    @api.post("/sessions/{session}/resume")
    def resume(session: str, payload: Decision, user: str = Depends(identity)):
        return run(user, session, payload)

    @api.get("/sessions/{session}/trace")
    def session_trace(session: str, response: Response, user: str = Depends(identity),
                      limit: int = Query(default=20, ge=1, le=50), before: int | None = Query(default=None, ge=1),
                      trace_id: str | None = Query(default=None, pattern=r"^[0-9a-f]{32}$")):
        try:
            trace = api.state.service.session_trace(user, session, limit=limit, before=before, trace_id=trace_id)
        except ValueError as exc:
            raise HTTPException(422, "无效的会话或参数") from exc
        response.headers["Cache-Control"] = "no-store"
        return trace

    web_dir = Path(__file__).with_name("web")
    # 只读分享链接单独成路由模块，避免把令牌校验混进复盘主流程。
    from lol_agent.app.share_api import build_router as build_share_router
    from lol_agent.app.matchup_api import build_router as build_matchup_router
    from lol_agent.app.compare_api import build_router as build_compare_router
    from lol_agent.app.reports_api import build_router as build_reports_router
    from lol_agent.app.highlights_api import build_router as build_highlights_router
    from lol_agent.app.live_api import build_router as build_live_router
    api.include_router(build_share_router())
    api.include_router(build_matchup_router())
    api.include_router(build_compare_router())
    api.include_router(build_reports_router())
    api.include_router(build_highlights_router())
    api.include_router(build_live_router())
    api.include_router(replay_client_router)
    if web_dir.is_dir():
        api.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return api


app = create_app()
