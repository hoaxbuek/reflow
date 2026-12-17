"""Weekly growth report route over cached history and timelines."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.features.reports.service import weekly_report
from lol_agent.security.access import identity


def build_router() -> APIRouter:
    router = APIRouter(tags=["reports"])

    @router.get("/reports/weekly")
    def weekly(request: Request, response: Response, limit: int = Query(default=10, ge=1, le=20),
               user: str = Depends(identity)):
        service = request.app.state.service
        response.headers["Cache-Control"] = "no-store"
        try:
            return weekly_report(service.settings, service.memory, user, limit)
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    return router
