"""Highlight windows and recap card routes over cached timelines."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi import Path as RoutePath

from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.features.highlights import service as highlights_service
from lol_agent.security.access import identity

GAME_ID_PATTERN = r"^[\w-]{1,80}$"


def build_router() -> APIRouter:
    router = APIRouter(tags=["highlights"])

    @router.get("/matches/{game_id}/highlights")
    def match_highlights(game_id: Annotated[str, RoutePath(pattern=GAME_ID_PATTERN)],
                         request: Request, response: Response,
                         limit: int = Query(default=highlights_service.DEFAULT_HIGHLIGHT_LIMIT, ge=1, le=10),
                         user: str = Depends(identity)):
        service = request.app.state.service
        response.headers["Cache-Control"] = "no-store"
        try:
            return highlights_service.highlights_for(service.settings, user, game_id, limit=limit)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.get("/matches/{game_id}/recap-card")
    def match_recap_card(game_id: Annotated[str, RoutePath(pattern=GAME_ID_PATTERN)],
                         request: Request, response: Response,
                         format: Literal["png", "json"] = Query(default="png"),
                         limit: int = Query(default=highlights_service.DEFAULT_RECAP_LIMIT, ge=1, le=10),
                         user: str = Depends(identity)):
        service = request.app.state.service
        response.headers["Cache-Control"] = "no-store"
        try:
            payload = highlights_service.recap_for(service.settings, user, game_id, limit=limit)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc
        if format == "json":
            return payload
        try:
            image = highlights_service.render_card_png(payload)
        except highlights_service.RecapCardUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        return Response(
            content=image,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="reflow-recap-{game_id}.png"',
            },
        )

    return router
