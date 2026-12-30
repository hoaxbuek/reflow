from lol_agent.data_sources.cn import sgp, timeline_cache
from lol_agent.data_sources.cn.lcu import (ClientError, connect, extract_augment_ids, extract_perk_ids, participants,
                                           position, review_match)
from lol_agent.security.identity import user_key


def _apply_summary(people, summary, identities=None):
    merged = [dict(p) for p in people if isinstance(p, dict)]
    if not summary:
        return merged, 0
    puuid_by_pid = {i.get("participantId"): (i.get("player") or {}).get("puuid")
                    for i in (identities or []) if isinstance(i, dict)}
    for entry in merged:
        if not entry.get("puuid") and puuid_by_pid.get(entry.get("participantId")):
            entry["puuid"] = puuid_by_pid[entry["participantId"]]
    with_positions, matched = sgp.merge_official_positions(merged, summary)
    return sgp.merge_official_loadout(with_positions, summary), matched


def fetch_timeline(client, account, game_id):
    game, player, frames = client.timeline(game_id, account)
    merged, matched = _apply_summary(participants(game), sgp.fetch_match_summary(client, game_id),
                                     game.get("participantIdentities"))
    if matched:
        player = next((p for p in merged if p.get("participantId") == player["participantId"]), player)
    else:
        merged = participants(game)
    roster = [{k: p[k] for k in ("participantId", "teamId", "championId", "teamPosition", "individualPosition",
                                 "spell1Id", "spell2Id") if k in p} for p in merged]
    for entry, p in zip(roster, merged):
        entry["timeline"] = {k: v for k, v in (p.get("timeline") or {}).items() if k in {"lane", "role"}}
        perk_ids = extract_perk_ids(p)
        if perk_ids:
            entry["perk_ids"] = perk_ids
        augment_ids = extract_augment_ids(p)
        if augment_ids:
            entry["augment_ids"] = augment_ids
    stats = player.get("stats") if isinstance(player.get("stats"), dict) else {}
    pos = position(player)
    return {
        "game_id": game_id, "player_id": player["participantId"], "participants": roster,
        "platformId": game.get("platformId"), "gameVersion": game.get("gameVersion"),
        # 顺带保存趋势页需要的战绩摘要，缓存时间线在客户端关闭时也能独立展示。
        "started_at": game.get("gameCreationDate") or game.get("gameCreation"),
        "queue_id": game.get("queueId"), "champion_id": player.get("championId"),
        "game_mode": game.get("gameMode"), "map_id": game.get("mapId"), "game_type": game.get("gameType"),
        "position": pos, "position_source": "official" if pos else "unavailable", "win": stats.get("win"),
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


def _review_match_from(meta, frames, roster=None, opponent_id=None, augment_map=None):
    cached = meta.get("participants") or []
    cached_by_pid = {p.get("participantId"): p for p in cached if isinstance(p, dict)}
    roster = [dict(p) for p in (roster or cached)]
    for entry in roster:
        src = cached_by_pid.get(entry.get("participantId")) or {}
        for key in ("teamPosition", "individualPosition", "spell1Id", "spell2Id", "perk_ids", "augment_ids"):
            if not entry.get(key) and src.get(key):
                entry[key] = src[key]
        if augment_map and augment_map.get(entry.get("participantId")):
            entry["augment_ids"] = list(augment_map[entry.get("participantId")])
    player = next((p for p in roster if p.get("participantId") == meta["player_id"]), None)
    if player is None and roster:
        fallback = next((p for p in cached if p.get("participantId") == meta["player_id"]), None)
        if fallback is not None:
            roster = [dict(p) for p in cached]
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
        summary = sgp.fetch_match_summary(client, meta["game_id"])
        identities = meta.get("participant_identities")
        merged_roster, matched_roster = _apply_summary(roster, summary)
        merged_meta, matched_meta = _apply_summary(meta.get("participants") or [], summary, identities)
        if matched_meta:
            meta = {**meta, "participants": merged_meta}
            own = next((p for p in merged_meta if p.get("participantId") == meta.get("player_id")), None)
            if own is not None:
                pos = position(own)
                meta = {**meta, "position": pos, "position_source": "official" if pos else "unavailable"}
            try:
                with timeline_cache.archive(settings.data_dir) as db:
                    timeline_cache.update_timeline_metadata(db, user_key(f"{user}\0{account}"), meta)
            except Exception:
                pass
    augment_map = {}
    for p in list(merged_roster) + list(merged_meta):
        if isinstance(p, dict) and p.get("augment_ids"):
            augment_map[p.get("participantId")] = list(p["augment_ids"])
    if augment_map:
        meta = {**meta, "participants": [
            ({**p, "augment_ids": augment_map[p["participantId"]]}
             if isinstance(p, dict) and augment_map.get(p.get("participantId")) else p)
            for p in (meta.get("participants") or [])
        ]}
        try:
            with connect(lockfile) as client:
                account = client.account()
                with timeline_cache.archive(settings.data_dir) as db:
                    timeline_cache.update_timeline_metadata(db, user_key(f"{user}\0{account}"), meta)
        except Exception:
            pass
    return _review_match_from(meta, frames, merged_roster if matched_roster else None, opponent_id,
                              augment_map=augment_map)


def load_cached_review_match_for_user(settings, user, game_id, opponent_id=None):
    """Return a user-owned cached match without LCU, rejecting cross-user or ambiguous owners."""
    with timeline_cache.archive(settings.data_dir) as db:
        key = user_key(user)
        owners = [row[0] for row in db.execute(
            "SELECT owner FROM history_owners WHERE user_key=? ORDER BY updated_ms DESC", (key,)
        ).fetchall()]
        if not owners:
            try:
                auth = settings.auth
                legacy_ok = len(auth.tokens) <= 1 and not auth.jwt_secret
            except Exception:
                legacy_ok = False
            if legacy_ok:
                owners = timeline_cache.owners_for_user(db, user)
        matches = []
        for owner in owners:
            cached = timeline_cache.read_timeline(db, owner, str(game_id))
            if cached:
                matches.append(cached)
    if not matches:
        raise ClientError("客户端不可用，且本地缓存中没有当前用户可确认的该对局时间线。")
    if len(matches) > 1:
        raise ClientError("该对局编号同时出现在多个已绑定账号下，离线模式无法唯一确认。")
    meta, frames = matches[0]
    return _review_match_from(meta, frames, None, opponent_id)
