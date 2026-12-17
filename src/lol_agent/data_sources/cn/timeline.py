from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError, connect, participants, position, review_match
from lol_agent.security.identity import user_key


def fetch_timeline(client, account, game_id):
    game, player, frames = client.timeline(game_id, account)
    roster = [{k: p[k] for k in ("participantId", "teamId", "championId", "teamPosition", "individualPosition")
               if k in p} for p in participants(game)]
    for entry, p in zip(roster, participants(game)):
        entry["timeline"] = {k: v for k, v in (p.get("timeline") or {}).items() if k in {"lane", "role"}}
    stats = player.get("stats") if isinstance(player.get("stats"), dict) else {}
    return {
        "game_id": game_id, "player_id": player["participantId"], "participants": roster,
        "platformId": game.get("platformId"), "gameVersion": game.get("gameVersion"),
        # 顺带保存趋势页需要的战绩摘要，缓存时间线在客户端关闭时也能独立展示。
        "started_at": game.get("gameCreationDate") or game.get("gameCreation"),
        "queue_id": game.get("queueId"), "champion_id": player.get("championId"),
        "position": position(player), "win": stats.get("win"),
    }, frames


def sync_recent(settings, user, lockfile=None):
    with connect(lockfile) as client:
        account = client.account()
        rows = client.history(20, puuid=account)
        owner = user_key(f"{user}\0{account}")
        with timeline_cache.archive(settings.data_dir) as db:
            timeline_cache.register_owner(db, owner, user)
            timeline_cache.save_history(db, owner, rows)
            known = timeline_cache.known_games(db, owner, settings.retention_days)
            count = 0
            failures = []
            recent = [str(row["game_id"]) for row in rows]
            previous = timeline_cache.previous_game_ids(db, owner, settings.retention_days)
            for game_id in dict.fromkeys(recent + previous):
                if game_id in known:
                    continue
                try:
                    metadata, frames = fetch_timeline(client, account, game_id)
                    count += timeline_cache.save_timeline(db, owner, metadata, frames)
                except ClientError as exc:
                    if game_id in recent:
                        failures.append(str(exc))
            if failures:
                raise ClientError(f"{len(failures)} 场时间线待重试。{failures[0]}")
            return count


def load_timeline(settings, user, lockfile=None, game_id=None):
    with connect(lockfile) as client:
        account = client.account()
        return cached_timeline(settings, user, client, account, game_id)


def cached_timeline(settings, user, client, account, game_id):
    if game_id is None:
        rows = client.history(1, puuid=account)
        if not rows:
            raise ClientError("当前账号没有可复盘的对局。")
        game_id = rows[0]["game_id"]
    owner = user_key(f"{user}\0{account}")
    with timeline_cache.archive(settings.data_dir) as db:
        timeline_cache.register_owner(db, owner, user)
        cached = timeline_cache.read_timeline(db, owner, game_id)
        if cached:
            return cached
        metadata, frames = fetch_timeline(client, account, game_id)
        timeline_cache.save_timeline(db, owner, metadata, frames)
        return metadata, frames


def _review_match_from(meta, frames, roster=None, opponent_id=None):
    roster = roster or meta.get("participants") or []
    player = next((p for p in roster if p.get("participantId") == meta["player_id"]), None)
    if player is None:
        roster = meta.get("participants") or []
        player = next((p for p in roster if p.get("participantId") == meta["player_id"]), None)
    if player is None:
        raise ClientError("无法从客户端详情或缓存确认当前玩家。")
    game = {**meta, "gameId": meta["game_id"], "participants": roster}
    return review_match(game, player, frames, opponent_id, allow_solo=True)


def load_review_match(settings, user, lockfile=None, opponent_id=None, game_id=None):
    with connect(lockfile) as client:
        account = client.account()
        meta, frames = cached_timeline(settings, user, client, account, game_id)
        try:
            roster = participants(client.get(f"/lol-match-history/v1/games/{meta['game_id']}"))
        except ClientError:
            roster = []
    return _review_match_from(meta, frames, roster, opponent_id)


def load_cached_review_match(settings, owner, game_id, opponent_id=None):
    """只读持久化时间线，不连接客户端；用于已签发分享链接的离线查看。"""
    with timeline_cache.archive(settings.data_dir) as db:
        cached = timeline_cache.read_timeline(db, owner, str(game_id))
    if not cached:
        raise ClientError("分享的对局缓存不存在或已超过保留期限，请让分享者重新生成链接。")
    meta, frames = cached
    return _review_match_from(meta, frames, None, opponent_id)
