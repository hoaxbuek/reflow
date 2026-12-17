"""多局趋势：把最近若干场的 10 分钟对位差、补刀和死亡数排成时间序列。

优先读取 match-history.sqlite3 中持久化的战绩摘要和时间线缓存，客户端关闭时也能查看。
只有缓存里找不到该用户的战绩记录时，才连接 LCU 拉取一次最近战绩并写回缓存。
"""
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, connect, position, review_match
from lol_agent.security.identity import user_key

DEFAULT_LIMIT = 20
TEN_MINUTE_MS = 600_000


def _frame_at(frames, timestamp_ms):
    candidates = [frame for frame in frames
                  if type(frame.get("timestamp")) is int and abs(frame["timestamp"] - timestamp_ms) <= 1_000]
    return min(candidates, key=lambda frame: abs(frame["timestamp"] - timestamp_ms), default=None)


def _match_from_cache(metadata, frames):
    """用缓存里的 roster 复原一局，避免为了趋势页再连一次客户端。"""
    roster = metadata.get("participants") or []
    player = next((p for p in roster if p.get("participantId") == metadata.get("player_id")), None)
    if player is None:
        raise ClientError("缓存的对局缺少当前玩家。")
    game = {**metadata, "gameId": metadata.get("game_id"), "participants": roster}
    return review_match(game, player, frames, None, allow_solo=True)


def _sample(match):
    frame = next((item for item in match.frames if item.minute == 10), None)
    if frame is None:
        return {"available": False, "reason": "缺少 10 分钟快照"}
    point = next((item for item in match.gold_points if abs(item.timestamp_ms - TEN_MINUTE_MS) <= 1_000), None)
    return {
        "available": True,
        "minute": 10,
        "gold_delta": (frame.player_gold - frame.opponent_gold) if frame.opponent_gold is not None else None,
        "team_delta": point.team_delta if point else None,
        "cs_delta": (frame.total_cs - frame.opponent_total_cs)
        if frame.opponent_total_cs is not None and frame.total_cs is not None else None,
        "level_delta": (frame.level - frame.opponent_level)
        if frame.level is not None and frame.opponent_level is not None else None,
        "deaths": len(match.player_deaths()),
        "source": f"{match.match_id}@10m",
    }


def _average(values):
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 1) if values else None


def _trend(values):
    """按由旧到新的六场比赛计算最近三场与之前三场的均值差。"""
    window = values[-6:]
    if len(window) < 6 or None in window:
        return None
    return round((sum(window[3:]) - sum(window[:3])) / 3, 1)


def _entry_from_history(row, game_id):
    return {"game_id": game_id, "started_at": row.get("started_at"),
            "champion_id": row.get("champion_id"), "win": row.get("win"),
            "queue_id": row.get("queue_id"), "position": row.get("position")}


def _entry_from_metadata(game_id, metadata):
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


def _recency_key(entry):
    game_id = str(entry.get("game_id") or "")
    if game_id.isdigit():
        return 1, int(game_id), ""
    return 0, 0, str(entry.get("started_at") or "")


def _cached_matches(db, owner, limit):
    entries = {}
    for row in timeline_cache.read_history(db, owner):
        game_id = str(row["game_id"])
        entries[game_id] = _entry_from_history(row, game_id)
    for game_id, metadata in timeline_cache.read_metadata(db, owner).items():
        fallback = _entry_from_metadata(game_id, metadata)
        if game_id in entries:
            entry = entries[game_id]
            for key in ("started_at", "champion_id", "win", "queue_id", "position"):
                if entry.get(key) is None and fallback.get(key) is not None:
                    entry[key] = fallback[key]
        else:
            entries[game_id] = fallback
    ordered = sorted(entries.values(), key=_recency_key, reverse=True)
    return ordered[:limit]


def trend_series(settings, user: str, limit: int = DEFAULT_LIMIT) -> dict:
    limit = max(1, min(int(limit), 20))
    with timeline_cache.archive(settings.data_dir) as db:
        owners = timeline_cache.owners_for_user(db, user)
        owner = owners[0] if owners else None
        history = _cached_matches(db, owner, limit) if owner else []
        if not history:
            with connect(settings.lockfile) as client:
                account = client.account()
                rows = client.history(limit, puuid=account)
                owner = user_key(f"{user}\0{account}")
                timeline_cache.register_owner(db, owner, user)
                timeline_cache.save_history(db, owner, rows)
            history = _cached_matches(db, owner, limit)
        matches = []
        # 客户端战绩是最新在前，趋势图和最近三场的计算按时间正序。
        for entry in reversed(history):
            game_id = entry["game_id"]
            cached = timeline_cache.read_timeline(db, owner, game_id)
            if cached is None:
                matches.append({**entry, "available": False, "reason": "尚未同步这局的时间线"})
                continue
            metadata, frames = cached
            try:
                match = _match_from_cache(metadata, frames)
            except ClientError as exc:
                matches.append({**entry, "available": False, "reason": str(exc)})
                continue
            matches.append({**entry, "position": match.player_position or entry.get("position"),
                            **_sample(match)})

    usable = [match for match in matches if match.get("available")]
    series = {
        "gold_delta": [match.get("gold_delta") for match in matches],
        "cs_delta": [match.get("cs_delta") for match in matches],
        "deaths": [match.get("deaths") for match in matches],
    }
    return {
        "count": len(matches),
        "verified": len(usable),
        "pending": len(matches) - len(usable),
        "matches": matches,
        "series": series,
        "average": {
            "gold_delta": _average(series["gold_delta"]),
            "cs_delta": _average(series["cs_delta"]),
            "deaths": _average(series["deaths"]),
        },
        "trend": {key: _trend(values) for key, values in series.items()},
        "sources": {match["source"]: f"{match['game_id']} 10 分钟对位差 {match['gold_delta']:+d} 金币"
                    for match in usable if match.get("gold_delta") is not None},
    }
