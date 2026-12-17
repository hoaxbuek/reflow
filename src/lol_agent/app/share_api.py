"""只读分享路由：生成和读取单局分享链接。

路由单独成模块，由 app/api.py 的 create_app 通过 include_router 挂载。
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field

from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.data_sources.cn.timeline import load_cached_review_match, load_review_match
from lol_agent.domain.review import Input
from lol_agent.features.highlights import service as highlights_service
from lol_agent.security.access import identity
from lol_agent.security.identity import user_key
from lol_agent.security.share import ShareError, issue_share, read_share


class ShareRequest(Input):
    game_id: str = Field(pattern=r"^[0-9]{1,20}$")
    ttl_seconds: int | None = Field(default=None, ge=3600, le=30 * 24 * 3600)


def build_router() -> APIRouter:
    router = APIRouter(tags=["share"])

    @router.post("/shares", status_code=201)
    def create_share(payload: ShareRequest, request: Request, user: str = Depends(identity)):
        settings = request.app.state.service.settings
        if not (settings.auth.jwt_secret or "").strip():
            raise HTTPException(503, "未配置 LOL_JWT_SECRET，无法生成或校验分享链接。")
        try:
            with connect(settings.lockfile) as client:
                owner = user_key(f"{user}\0{client.account()}")
        except (ClientError, OSError) as exc:
            raise HTTPException(503, "无法读取当前游戏账号，无法生成分享链接。") from exc
        try:
            issued = issue_share(settings, user, payload.game_id, owner=owner,
                                 **({"ttl_seconds": payload.ttl_seconds} if payload.ttl_seconds else {}))
        except ShareError as exc:
            raise HTTPException(exc.status, exc.message) from exc
        return {**issued, "path": f"/shares/{issued['token']}"}

    def share_context(settings, token, request):
        limiter = request.app.state.rate_limiter
        host = request.client.host if request.client else "unknown"
        limiter.admit(("share", "host", host), 60)
        try:
            return read_share(settings, token)
        except ShareError as exc:
            raise HTTPException(exc.status, exc.message) from exc

    @router.get("/shares/{token}")
    def read_shared(token: str, request: Request):
        settings = request.app.state.service.settings
        payload = share_context(settings, token, request)
        try:
            if payload.get("owner"):
                match = load_cached_review_match(settings, payload["owner"], payload["game_id"])
            else:
                match = load_review_match(settings, payload["sub"], lockfile=settings.lockfile,
                                          game_id=payload["game_id"])
        except ClientError as exc:
            status = 404 if "缓存不存在" in str(exc) else 503
            raise HTTPException(status, str(exc)) from exc
        return {**match.model_dump(), "shared_by": payload["sub"], "read_only": True,
                "shared_expires_at": payload["exp"]}

    @router.get("/shares/{token}/highlights")
    def shared_highlights(token: str, request: Request, response: Response,
                          limit: int = Query(default=highlights_service.DEFAULT_HIGHLIGHT_LIMIT, ge=1, le=10)):
        settings = request.app.state.service.settings
        response.headers["Cache-Control"] = "no-store"
        payload = share_context(settings, token, request)
        try:
            return highlights_service.highlights_for_share(settings, payload, limit=limit)
        except ClientError as exc:
            status = 404 if "缓存不存在" in str(exc) else 503
            raise HTTPException(status, str(exc)) from exc

    @router.get("/shares/{token}/recap-card")
    def shared_recap_card(token: str, request: Request, response: Response,
                          format: Literal["png", "json"] = Query(default="png"),
                          limit: int = Query(default=highlights_service.DEFAULT_RECAP_LIMIT, ge=1, le=10)):
        settings = request.app.state.service.settings
        response.headers["Cache-Control"] = "no-store"
        payload = share_context(settings, token, request)
        try:
            card = highlights_service.recap_for_share(settings, payload, limit=limit)
        except ClientError as exc:
            status = 404 if "缓存不存在" in str(exc) else 503
            raise HTTPException(status, str(exc)) from exc
        if format == "json":
            return card
        try:
            image = highlights_service.render_card_png(card)
        except highlights_service.RecapCardUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        filename = f"reflow-recap-{payload['game_id']}.png"
        return Response(
            content=image,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    return router
