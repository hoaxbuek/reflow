"""按本局英雄组合读取对位知识的路由，只读且不接触对局数据。"""
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from lol_agent.rag.matchup import matchup_entries
from lol_agent.rag.retrieval import Note, load_review_notes
from lol_agent.security.access import identity


def _notes_for(data_dir: str) -> list[Note]:
    return _notes_cached(data_dir)


@lru_cache(maxsize=4)
def _notes_cached(data_dir: str) -> list[Note]:
    return load_review_notes(Path(data_dir))


def build_router() -> APIRouter:
    router = APIRouter(tags=["knowledge"])

    @router.get("/knowledge/matchup")
    def matchup(request: Request,
                player_champion_id: int | None = Query(default=None, ge=1, le=10000),
                opponent_champion_id: int | None = Query(default=None, ge=1, le=10000),
                limit: int = Query(default=3, ge=1, le=5),
                patch: str | None = Query(default=None, max_length=40),
                user: str = Depends(identity)):
        if player_champion_id is None and opponent_champion_id is None:
            return {"count": 0, "entries": []}
        try:
            notes = _notes_for(str(request.app.state.service.settings.data_dir))
        except (OSError, ValueError) as exc:
            raise HTTPException(503, "知识库暂时无法读取。") from exc
        entries = matchup_entries(notes, player_champion_id, opponent_champion_id, limit, patch=patch)
        return {"count": len(entries), "entries": entries,
                "champions": {"player": player_champion_id, "opponent": opponent_champion_id}}

    return router
