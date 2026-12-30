import json
import logging
from asyncio import Queue, get_running_loop, wait_for
from collections import OrderedDict
from contextlib import asynccontextmanager, closing
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Thread

from anyio import create_task_group
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi import Path as RoutePath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from lol_agent.app.replay_client_api import router as replay_client_router
from lol_agent.data_sources.cn.timeline import load_cached_review_match_for_user, load_review_match
from lol_agent.features.replay.service import analyze_clip, analyze_replay_file
from lol_agent.features.review.cancellation import ReviewCancelled
from lol_agent.features.review.service import ReviewSourceError, Service, SessionConflict
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.features.replay.models import ReplayFileInput, ReplayInput
from lol_agent.domain.review import Decision, Review
from lol_agent.llm.provider import replay_reasoner_provider, vision_provider
from lol_agent.observability.events import emit
from lol_agent.rag.hex_panel import build_hex_augment_panel
from lol_agent.rag.stats_store import Hex101Store
from lol_agent.security.access import RateLimiter, identity


# Streaming reviews hold one worker thread each; bound them explicitly.
_stream_slots = BoundedSemaphore(8)
_HEX_PANEL_STORE = Hex101Store()
_AUGMENT_ICON_CACHE: OrderedDict[str, bytes] = OrderedDict()
_AUGMENT_ICON_CACHE_LOCK = Lock()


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


class _NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200 and (
            path in ("", "/", ".") or path.endswith((".html", ".js", ".css"))
        ):
            response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(settings: Settings | None = None):
    @asynccontextmanager
    async def lifespan(app):
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        with closing(Service(settings or Settings.load())) as service:
            app.state.service = service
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
            if result.get("frame_observations"):
                clip["frame_observations"] = result["frame_observations"]
            api.state.service.remember_replay(user, payload.match, result["trace_id"], clip)
            result["replay_ref"] = result["trace_id"]
        return result

    @api.post("/replay/file-analysis")
    def replay_file_analysis(payload: ReplayFileInput, user: str = Depends(identity)):
        timeline_source = "lcu"
        try:
            match = load_review_match(api.state.service.settings, user, game_id=payload.game_id,
                                      lockfile=api.state.service.settings.lockfile)
        except ClientError:
            try:
                match = load_cached_review_match_for_user(
                    api.state.service.settings, user, payload.game_id
                )
            except ClientError as exc:
                raise HTTPException(503, str(exc)) from exc
            timeline_source = "cache"
        if match.server.casefold() != payload.platform.casefold():
            raise HTTPException(409, "回放文件的大区与客户端对局不一致。")
        result = analyze_replay_file(match)
        api.state.service.remember_replay(user, match, result["trace_id"])
        return {
            **result,
            "replay_ref": result["trace_id"],
            "match": match.model_dump(),
            "timeline_source": timeline_source,
        }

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

    @api.get("/client/matches/{game_id}/augments")
    def client_match_augments(game_id: int = RoutePath(gt=0), user: str = Depends(identity)):
        settings = api.state.service.settings
        try:
            match = load_review_match(settings, user, lockfile=settings.lockfile, game_id=str(game_id))
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        cherry_items = []
        try:
            with connect(settings.lockfile) as client:
                raw = client.get_json("/lol-game-data/assets/v1/cherry-augments.json")
                if isinstance(raw, list):
                    cherry_items = raw
        except ClientError:
            cherry_items = []
        return build_hex_augment_panel(match, _HEX_PANEL_STORE, cherry_items)

    @api.get("/client/augments/icon")
    def client_augment_icon(path: str = Query(min_length=1, max_length=220), user: str = Depends(identity)):
        if (not path.startswith("/lol-game-data/assets/") or not path.lower().endswith(".png")
                or ".." in path or "\\" in path or "://" in path or "?" in path or "#" in path):
            raise HTTPException(400, "非法的强化图标资源路径")
        with _AUGMENT_ICON_CACHE_LOCK:
            cached = _AUGMENT_ICON_CACHE.get(path)
            if cached is not None:
                _AUGMENT_ICON_CACHE.move_to_end(path)
        if cached is not None:
            return Response(content=cached, media_type="image/png",
                            headers={"Cache-Control": "private, max-age=86400"})
        settings = api.state.service.settings
        try:
            with connect(settings.lockfile) as client:
                resp = client.http.get(path)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "读取客户端强化图标失败") from exc
        if resp.status_code != 200 or not resp.content:
            raise HTTPException(404, "客户端未提供该强化图标")
        data = resp.content
        with _AUGMENT_ICON_CACHE_LOCK:
            if len(_AUGMENT_ICON_CACHE) >= 512:
                _AUGMENT_ICON_CACHE.popitem(last=False)
            _AUGMENT_ICON_CACHE[path] = data
        return Response(content=data, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=86400"})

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
                    on_progress=lambda stage: publish({"type": "progress", "stage": stage}),
                    on_reset=lambda reason="retry": publish({"type": "reset_draft", "reason": reason}),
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
    from lol_agent.app.matchup_api import build_router as build_matchup_router
    api.include_router(build_matchup_router())
    api.include_router(replay_client_router)
    if web_dir.is_dir():
        api.mount("/", _NoCacheStaticFiles(directory=web_dir, html=True), name="web")

    return api


app = create_app()
