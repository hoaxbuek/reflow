"""Cache-first helpers for archived LCU history and timelines.

Comparison and weekly reports read the persisted match archive without needing
the League Client. The helpers mirror the cache namespace resolution used by
timeline sync and the trends service.
"""
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, position, review_match


def entry_from_history(row, game_id):
    return {"game_id": game_id, "started_at": row.get("started_at"),
            "champion_id": row.get("champion_id"), "win": row.get("win"),
            "queue_id": row.get("queue_id"), "position": row.get("position")}


def entry_from_metadata(game_id, metadata):
    roster = metadata.get("participants") or []
    player = next((p for p in roster if p.get("participantId") == metadata.get("player_id")), {})
    return {
        "game_id": game_id,
        "started_at": metadata.get("started_at"),
        "champion_id": metadata.get("champion_id", player.get("championId")),
        "win": metadata.get("win"),
        "queue_id": metadata.get("queue_id"),
        "position": metadata.get("position") or position(player),
    }


def recency_key(entry):
    game_id = str(entry.get("game_id") or "")
    if game_id.isdigit():
        return 1, int(game_id), ""
    return 0, 0, str(entry.get("started_at") or "")


def summaries(db, owner, limit=20):
    """Merged history rows and timeline metadata, newest first."""
    entries = {}
    for row in timeline_cache.read_history(db, owner):
        game_id = str(row["game_id"])
        entries[game_id] = entry_from_history(row, game_id)
    for game_id, metadata in timeline_cache.read_metadata(db, owner).items():
        fallback = entry_from_metadata(game_id, metadata)
        if game_id in entries:
            entry = entries[game_id]
            for key in ("started_at", "champion_id", "win", "queue_id", "position"):
                if entry.get(key) is None and fallback.get(key) is not None:
                    entry[key] = fallback[key]
        else:
            entries[game_id] = fallback
    ordered = sorted(entries.values(), key=recency_key, reverse=True)
    return ordered[:limit] if limit else ordered


def read(db, owner, game_id):
    """Return (metadata, frames) for a cached game, or (None, None)."""
    cached = timeline_cache.read_timeline(db, owner, str(game_id))
    if not cached:
        return None, None
    return cached


def build_match(metadata, frames):
    roster = metadata.get("participants") or []
    player = next((p for p in roster if p.get("participantId") == metadata.get("player_id")), None)
    if player is None:
        raise ClientError("缓存的对局缺少当前玩家。")
    game = {**metadata, "gameId": metadata.get("game_id"), "participants": roster}
    return review_match(game, player, frames, None, allow_solo=True)
