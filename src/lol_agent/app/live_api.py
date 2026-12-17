"""Live in-game companion route backed by the local League Client."""
from fastapi import APIRouter, Depends, Request, Response

from lol_agent.features.live.service import collect_live_status
from lol_agent.security.access import identity_poll


def build_router() -> APIRouter:
    router = APIRouter(tags=["live"])

    @router.get("/client/live")
    def client_live(request: Request, response: Response, user: str = Depends(identity_poll)):
        response.headers["Cache-Control"] = "no-store"
        service = request.app.state.service
        return collect_live_status(service.settings, user)

    return router
