"""Multi-match comparison routes backed by cached history and timelines."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field

from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.domain.review import Input
from lol_agent.features.compare.service import CompareError, compare_matches
from lol_agent.security.access import identity


class CompareRequest(Input):
    game_ids: list[Annotated[str, Field(pattern=r"^[\w-]{1,80}$")]] = Field(min_length=2, max_length=3)


def build_router() -> APIRouter:
    router = APIRouter(tags=["compare"])

    def run(request: Request, response: Response, game_ids, user: str):
        service = request.app.state.service
        response.headers["Cache-Control"] = "no-store"
        try:
            return compare_matches(service.settings, user, game_ids)
        except CompareError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ClientError as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.get("/compare")
    def compare_get(request: Request, response: Response,
                    game_ids: str = Query(min_length=1, max_length=300),
                    user: str = Depends(identity)):
        return run(request, response, game_ids, user)

    @router.post("/compare")
    def compare_post(payload: CompareRequest, request: Request, response: Response,
                     user: str = Depends(identity)):
        return run(request, response, payload.game_ids, user)

    return router
