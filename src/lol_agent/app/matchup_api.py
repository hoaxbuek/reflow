"""按本局英雄组合读取对位知识的路由，只读且不接触对局数据。"""
from fastapi import APIRouter, Depends, Query, Request

from lol_agent.rag.aliases import entities_in_text, lookup_entities
from lol_agent.rag.matchup import matchup_entries
from lol_agent.security.access import identity

_ALIAS_TYPES = ("champion", "monster", "item", "spell", "rune", "mode")


def build_router() -> APIRouter:
    router = APIRouter(tags=["knowledge"])

    @router.get("/knowledge/matchup")
    def matchup(request: Request,
                player_champion_id: int | None = Query(default=None, ge=1, le=10000),
                opponent_champion_id: int | None = Query(default=None, ge=1, le=10000),
                limit: int = Query(default=3, ge=1, le=5),
                patch: str | None = Query(default=None, max_length=40),
                lane: str | None = Query(default=None, pattern="^(TOP|JUNGLE|MIDDLE|BOTTOM|UTILITY)$"),
                user: str = Depends(identity)):
        if player_champion_id is None and opponent_champion_id is None:
            return {"count": 0, "entries": []}
        # 复用 Service 已加载的知识库，避免每个 data_dir 再缓存一份（每份约 55 MB）并保证口径一致。
        notes = request.app.state.service.notes
        entries = matchup_entries(notes, player_champion_id, opponent_champion_id, limit, patch=patch, lane=lane)
        return {"count": len(entries), "entries": entries,
                "champions": {"player": player_champion_id, "opponent": opponent_champion_id}}

    @router.get("/knowledge/aliases")
    def aliases_lookup(q: str = Query(min_length=1, max_length=80),
                       type: str | None = Query(default=None, pattern="^(champion|monster|item|spell|rune|mode)$"),
                       user: str = Depends(identity)):
        entity_types = (type,) if type else _ALIAS_TYPES
        exact = lookup_entities(q, entity_type=type)
        hits = exact or entities_in_text(q, entity_types=entity_types)
        return {"query": q, "type": type, "count": len(hits), "entities": hits}

    return router
