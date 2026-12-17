"""Live in-game companion status backed by the local League Client.

The payload is intentionally sanitized and minimal: queue, champion, game time,
player KDA/CS/gold/level, team summary and objectives. Summoner names, PUUIDs
and raw LCU documents never leave this module. When the client is offline or
not in a game the endpoint still returns HTTP 200 with explicit availability
metadata and, if present, a stale sanitized snapshot from the local cache.
"""
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.security.identity import user_key

STALE_AFTER_SECONDS = 30
CACHE_VERSION = 1
QUEUE_NAMES = {
    400: "普通征召", 420: "单排/双排", 430: "普通自选", 440: "灵活组排",
    450: "极地大乱斗", 490: "快速匹配", 700: "冠军杯赛", 900: "无限乱斗", 1700: "斗魂竞技场",
}
SIDE_LABELS = {"ORDER": "蓝方", "CHAOS": "红方"}
POSITIONS = {"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"}
OBJECTIVE_COUNTERS = ("dragons", "barons", "heralds", "turrets", "inhibitors", "aces")
OBJECTIVE_EVENT_TYPES = {
    "DragonKill": ("dragon", "dragons", "DragonType"),
    "BaronKill": ("baron", "barons", None),
    "HeraldKill": ("herald", "heralds", None),
    "TurretKilled": ("turret", "turrets", None),
    "InhibitorKilled": ("inhibitor", "inhibitors", None),
    "Ace": ("ace", "aces", None),
}


def _safe_text(value, limit=80):
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if ch.isprintable()).strip()
    return text[:limit] or None


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _count(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and math.isfinite(value):
        number = int(round(value))
    else:
        return None
    return number if number >= 0 else None


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _queue(session) -> dict | None:
    if not isinstance(session, dict):
        return None
    game_data = session.get("gameData")
    if not isinstance(game_data, dict):
        return None
    queue = game_data.get("queue")
    if not isinstance(queue, dict):
        return None
    queue_id = _count(queue.get("id"))
    raw_name = _safe_text(queue.get("name"), 60)
    name = QUEUE_NAMES.get(queue_id) or raw_name or (f"队列 {queue_id}" if queue_id is not None else None)
    if queue_id is None and not name:
        return None
    return {"id": queue_id, "name": name}


def sanitize_live_game(session, allgamedata) -> dict:
    """Convert raw LCU live data into a minimal, sanitized snapshot."""
    if not isinstance(allgamedata, dict):
        raise ValueError("实时对局数据缺失")
    game_data = allgamedata.get("gameData") if isinstance(allgamedata.get("gameData"), dict) else {}
    game_time = _number(game_data.get("gameTime"))
    if game_time is None:
        raise ValueError("实时对局缺少游戏时间")
    active = allgamedata.get("activePlayer") if isinstance(allgamedata.get("activePlayer"), dict) else {}
    raw_players = allgamedata.get("allPlayers") if isinstance(allgamedata.get("allPlayers"), list) else []
    players = [entry for entry in raw_players if isinstance(entry, dict)]
    active_name = active.get("summonerName")
    player = next((entry for entry in players if entry.get("summonerName") == active_name), None)
    if player is None and players:
        player = players[0]
    player = player or {}
    side = player.get("team") if player.get("team") in SIDE_LABELS else None
    scores = player.get("scores") if isinstance(player.get("scores"), dict) else {}
    kills = _count(scores.get("kills"))
    deaths = _count(scores.get("deaths"))
    assists = _count(scores.get("assists"))
    cs = _count(scores.get("creepScore"))
    if cs is None:
        cs = _count(scores.get("minionKills"))
    level = _count(active.get("level"))
    if level is None:
        level = _count(player.get("level"))
    gold = _number(active.get("currentGold"))
    champion_name = _safe_text(active.get("championName"), 60) or _safe_text(player.get("championName"), 60)
    position = player.get("position") if player.get("position") in POSITIONS else None

    totals = {team: {"kills": 0, "deaths": 0, "assists": 0, "seen": False} for team in SIDE_LABELS}
    name_to_side = {}
    for entry in players:
        entry_side = entry.get("team")
        if entry_side in SIDE_LABELS:
            name = entry.get("summonerName")
            if isinstance(name, str) and name:
                name_to_side[name] = entry_side
        if entry_side not in totals:
            continue
        entry_scores = entry.get("scores") if isinstance(entry.get("scores"), dict) else {}
        for key in ("kills", "deaths", "assists"):
            value = _count(entry_scores.get(key))
            if value is not None:
                totals[entry_side][key] += value
                totals[entry_side]["seen"] = True
    team_summary = {"side": side, "label": SIDE_LABELS.get(side, "未知")}
    if side and totals[side]["seen"]:
        team_summary.update({key: totals[side][key] for key in ("kills", "deaths", "assists")})
    else:
        team_summary.update({"kills": None, "deaths": None, "assists": None})

    event_container = allgamedata.get("events")
    raw_events = []
    if isinstance(event_container, dict):
        raw_events = event_container.get("Events") or event_container.get("events") or []
    elif isinstance(event_container, list):
        raw_events = event_container
    if not isinstance(raw_events, list):
        raw_events = []
    objectives = {team: {key: 0 for key in OBJECTIVE_COUNTERS} for team in SIDE_LABELS}
    objective_events = []

    def event_side(event):
        explicit = event.get("AcingTeam")
        if explicit in SIDE_LABELS:
            return explicit
        killer = event.get("KillerName")
        if isinstance(killer, str):
            return name_to_side.get(killer)
        return None

    for event in raw_events:
        if not isinstance(event, dict):
            continue
        name = event.get("EventName")
        if not isinstance(name, str) or name not in OBJECTIVE_EVENT_TYPES:
            continue
        kind, counter, subtype_key = OBJECTIVE_EVENT_TYPES[name]
        event_team = event_side(event)
        if event_team in objectives:
            objectives[event_team][counter] += 1
        if len(objective_events) >= 40:
            continue
        time_seconds = _number(event.get("EventTime"))
        item = {
            "type": kind,
            "team": event_team,
            "time_seconds": round(time_seconds, 1) if time_seconds is not None else None,
        }
        if subtype_key:
            subtype = _safe_text(event.get(subtype_key), 40)
            if subtype:
                item["subtype"] = subtype
        if name == "DragonKill":
            stolen = event.get("Stolen")
            if isinstance(stolen, (bool, str)):
                item["stolen"] = stolen is True or str(stolen).lower() == "true"
        objective_events.append(item)

    return {
        "queue": _queue(session),
        "game_time_seconds": round(max(0.0, game_time), 1),
        "champion": {"name": champion_name or "未知英雄"},
        "player": {
            "level": level, "kills": kills, "deaths": deaths, "assists": assists,
            "cs": cs, "gold": round(gold) if gold is not None else None,
            "team": side, "position": position,
        },
        "team": team_summary,
        "objectives": {**objectives, "events": objective_events},
    }


def _cache_path(settings, user: str) -> Path:
    return Path(settings.data_dir) / f"live-status-{user_key(user)}.json"


def _read_cache(settings, user: str):
    try:
        raw = json.loads(_cache_path(settings, user).read_text("utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(raw, dict) or raw.get("version") != CACHE_VERSION:
        return None
    captured_at = _number(raw.get("captured_at"))
    snapshot = raw.get("snapshot")
    if captured_at is None or not isinstance(snapshot, dict):
        return None
    if not isinstance(snapshot.get("player"), dict) or not isinstance(snapshot.get("champion"), dict):
        return None
    return {"captured_at": captured_at, "snapshot": snapshot}


def _write_cache(settings, user: str, snapshot: dict, captured_at: float):
    path = _cache_path(settings, user)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps({
            "version": CACHE_VERSION, "captured_at": captured_at, "snapshot": snapshot,
        }, ensure_ascii=False), "utf-8")
        os.replace(temporary, path)
    except OSError:
        pass


def _base_payload() -> dict:
    return {
        "available": False,
        "in_game": False,
        "state": "offline",
        "stale": False,
        "source": None,
        "phase": None,
        "captured_at": None,
        "age_seconds": None,
        "stale_after_seconds": STALE_AFTER_SECONDS,
        "cache_used": False,
        "message": "",
        "queue": None,
        "game_time_seconds": None,
        "champion": None,
        "player": None,
        "team": None,
        "objectives": None,
        "last_game": None,
    }


def _without_live(base: dict, state: str, message: str, cached, now_epoch: float,
                  *, phase: str | None = None) -> dict:
    payload = {**base, "state": state, "phase": phase, "message": message}
    if cached:
        age = max(0.0, round(now_epoch - cached["captured_at"], 1))
        captured = _iso(cached["captured_at"])
        stale = age > STALE_AFTER_SECONDS
        last_game = {**cached["snapshot"], "captured_at": captured,
                     "age_seconds": age, "stale": stale}
        payload.update({
            "last_game": last_game,
            "captured_at": captured,
            "age_seconds": age,
            "stale": stale,
            "cache_used": True,
        })
    return payload


def collect_live_status(settings, user: str, *, now: float | None = None,
                        client_factory=None) -> dict:
    """Collect live status without raising on offline or non-game states."""
    current = time.time() if now is None else float(now)
    cached = _read_cache(settings, user)
    base = _base_payload()
    factory = client_factory or (lambda: connect(settings.lockfile))
    try:
        with factory() as client:
            live = client.live_game()
    except (ClientError, OSError):
        return _without_live(base, "offline", "未连接本机 League Client，当前无实时对局数据。",
                             cached, current)
    except Exception:
        return _without_live(base, "offline", "本机客户端实时对局接口暂时不可用。", cached, current)
    if not isinstance(live, dict):
        return _without_live(base, "unavailable", "客户端返回了无法识别的实时对局数据。",
                             cached, current)
    phase = _safe_text(live.get("phase"), 40)
    if phase != "InProgress":
        label = phase or "未知"
        return _without_live(base, "not_in_game", f"当前未在对局中（阶段：{label}）。",
                             cached, current, phase=phase)
    try:
        snapshot = sanitize_live_game(live.get("session"), live.get("allgamedata"))
    except (ValueError, TypeError, KeyError, AttributeError):
        return _without_live(base, "unavailable", "对局进行中，但实时对局数据不完整。",
                             cached, current, phase=phase)
    _write_cache(settings, user, snapshot, current)
    return {
        **base,
        **snapshot,
        "available": True,
        "in_game": True,
        "state": "in_game",
        "stale": False,
        "source": "lcu",
        "phase": phase,
        "captured_at": _iso(current),
        "age_seconds": 0.0,
        "cache_used": False,
        "message": "实时对局数据来自本机客户端。",
    }
