"""Read-only adapter for the League Client running on the player's computer."""
import os
import re
import ssl
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from lol_agent.domain.review import (Frame, GameEvent, GoldPoint, Match, MatchParticipant,
                                     ParticipantFrameState, PlayerPerformance)


def _int_or_none(value):
    return value if type(value) is int else None


def _position_or_none(value):
    if isinstance(value, dict) and type(value.get("x")) is int and type(value.get("y")) is int:
        return {"x": value["x"], "y": value["y"]}
    return None


def extract_perk_ids(p: dict) -> list[int]:
    explicit = p.get("perk_ids")
    if isinstance(explicit, list) and explicit:
        return [v for v in explicit if type(v) is int][:10]
    stats = p.get("stats") if isinstance(p.get("stats"), dict) else {}
    return [pid for i in range(6) if type(pid := stats.get(f"perk{i}")) is int]


class ClientError(ValueError):
    """Safe to show to the player."""


@dataclass(frozen=True)
class Credentials:
    port: int
    password: str = field(repr=False)

    @classmethod
    def parse(cls, port, password):
        if not str(port).isdecimal() or not 1 <= int(port) <= 65535 or not password:
            raise ClientError("客户端连接信息不完整，请进入游戏大厅后重试。")
        return cls(int(port), password)


_AUTO_CREDENTIALS_SUCCESS_TTL = 5.0
_AUTO_CREDENTIALS_FAILURE_COOLDOWN = 5.0
_auto_credentials_lock = Lock()
_auto_credentials_cache: tuple[float, Credentials | None, str] | None = None


def credentials(lockfile: Path | None):
    if lockfile is not None:
        try:
            with lockfile.open("r", encoding="utf-8") as file:
                parts = file.read(4096).strip().split(":")
        except (OSError, UnicodeError):
            raise ClientError("无法读取 lockfile，请检查客户端是否已登录以及文件路径。") from None
        if len(parts) != 5 or parts[4] != "https":
            raise ClientError("lockfile 格式无效，请选择 LeagueClient 生成的 lockfile。")
        return Credentials.parse(parts[2], parts[3])

    if os.name != "nt":
        raise ClientError("请在运行客户端的电脑上指定 --lockfile。")
    return auto_credentials()


def auto_credentials() -> Credentials:
    # 单飞锁让并发未命中共享同一次 PowerShell 探测；失败冷却与短暂成功缓存避免风暴重复拉起子进程。
    global _auto_credentials_cache
    with _auto_credentials_lock:
        now = monotonic()
        cached = _auto_credentials_cache
        if cached is not None and now < cached[0]:
            if cached[1] is not None:
                return cached[1]
            raise ClientError(cached[2])
        try:
            found = _probe_windows_credentials()
        except ClientError as exc:
            _auto_credentials_cache = (now + _AUTO_CREDENTIALS_FAILURE_COOLDOWN, None, str(exc))
            raise
        _auto_credentials_cache = (now + _AUTO_CREDENTIALS_SUCCESS_TTL, found, "")
        return found


def _probe_windows_credentials() -> Credentials:
    from lol_agent.data_sources.cn.windows import league_command_line

    command = "Get-Process -Name LeagueClientUx -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id"
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise ClientError("无法自动检测客户端，请指定 --lockfile。") from None
    found = set()
    for pid in result.stdout.split():
        if not pid.isdigit():
            continue
        try:
            line = league_command_line(int(pid))
        except Exception:
            continue
        port = re.search(r'--app-port=(\d+)', line)
        token = re.search(r'--remoting-auth-token=([^\s"]+)', line)
        if port and token:
            found.add(Credentials.parse(port[1], token[1]))
    if len(found) != 1:
        raise ClientError(
            "未能读取唯一客户端的连接信息。请确认当前用户已进入大厅，或使用 --lockfile 指定有效的客户端连接文件。"
        )
    return found.pop()


def riot_loopback_tls() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # LCU certificates can use Riot's local DNS name. Trust only Riot's CA
    # and fix the destination to loopback, including when a proxy is configured.
    context.check_hostname = False
    context.load_verify_locations(cafile=str(Path(__file__).with_name("riotgames.pem")))
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


@contextmanager
def connect(lockfile: Path | None = None):
    auth = credentials(lockfile)
    with httpx.Client(base_url=f"https://127.0.0.1:{auth.port}", auth=("riot", auth.password),
                      timeout=10, verify=riot_loopback_tls(), trust_env=False, follow_redirects=False) as http:
        yield LeagueClient(http)


class LeagueClient:
    def __init__(self, http: httpx.Client):
        self.http = http

    def get_json(self, path, **params):
        try:
            response = self.http.get(path, params=params)
        except httpx.RequestError:
            raise ClientError("无法连接本机 LeagueClient。请检查大厅、客户端证书及连接状态。") from None
        if response.status_code in (401, 403):
            raise ClientError("客户端拒绝认证，请重新进入大厅后重试。")
        if response.status_code == 404:
            raise ClientError("客户端未提供该数据。请确认已进入大厅、对局存在且该版本支持查询。")
        if not response.is_success:
            raise ClientError(f"客户端战绩接口返回 HTTP {response.status_code}。")
        try:
            return response.json()
        except (ValueError, UnicodeError):
            raise ClientError("无法识别客户端响应格式。") from None

    def get(self, path, **params):
        data = self.get_json(path, **params)
        if not isinstance(data, dict):
            raise ClientError("无法识别客户端响应格式。")
        return data

    def live_game(self):
        """Read gameflow phase and, while in a game, sanitized-source live data."""
        phase = self.get_json("/lol-gameflow/v1/gameflow-phase")
        if not isinstance(phase, str) or not phase:
            raise ClientError("客户端未返回有效的游戏阶段。")
        result = {"phase": phase, "session": None, "allgamedata": None}
        if phase != "InProgress":
            return result
        try:
            result["session"] = self.get("/lol-gameflow/v1/session")
        except ClientError:
            result["session"] = None
        try:
            result["allgamedata"] = self.get("/liveclientdata/allgamedata")
        except ClientError:
            result["allgamedata"] = None
        if result["allgamedata"] is None:
            result["allgamedata"] = self._live_client_data()
        if result["allgamedata"] is None:
            raise ClientError("对局进行中，但未读取到实时对局数据。")
        return result

    def _live_client_data(self):
        # The in-game Live Client Data API listens on the game process port.
        try:
            with httpx.Client(base_url="https://127.0.0.1:2999", timeout=2,
                              verify=riot_loopback_tls(), trust_env=False) as http:
                response = http.get("/liveclientdata/allgamedata")
            if not response.is_success:
                return None
            data = response.json()
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError, UnicodeError, OSError):
            return None

    def account(self):
        puuid = self.get("/lol-summoner/v1/current-summoner").get("puuid")
        if not isinstance(puuid, str) or not puuid:
            raise ClientError("当前账号资料未就绪，请进入大厅后重试。")
        return puuid

    def history(self, limit: int, *, puuid=None):
        puuid = puuid or self.account()
        data = self.get(f"/lol-match-history/v1/products/lol/{quote(puuid, safe='')}/matches",
                        begIndex=0, endIndex=limit - 1)
        container = data.get("games")
        games = container.get("games") if isinstance(container, dict) else container
        if not isinstance(games, list):
            raise ClientError("客户端战绩列表结构发生变化。")
        rows = []
        for game in games[:limit]:
            if not isinstance(game, dict) or not game.get("gameId"):
                raise ClientError("客户端返回了缺少对局编号的记录。")
            rows.append(summary(game, puuid))
        return rows

    def latest_match(self, opponent_id=None):
        puuid = self.account()
        recent = self.history(1, puuid=puuid)
        if not recent:
            raise ClientError("当前账号还没有可复盘的对局。")
        return self.match(recent[0]["game_id"], opponent_id, puuid=puuid, allow_solo=True)

    def match(self, game_id, opponent_id=None, *, puuid=None, allow_solo=False):
        game, player, frames = self.timeline(game_id, puuid)
        return review_match(game, player, frames, opponent_id, allow_solo)

    def timeline(self, game_id, puuid=None):
        puuid = puuid or self.account()
        game = self.get(f"/lol-match-history/v1/games/{game_id}")
        player = find_player(game, puuid)
        if not player or str(game.get("gameId")) != str(game_id):
            raise ClientError("无法在该局确认当前登录玩家或对局编号。")
        timeline = self.get(f"/lol-match-history/v1/game-timelines/{game_id}")
        frames = timeline.get("frames")
        if not isinstance(frames, list) or not frames:
            raise ClientError("客户端尚未提供逐分钟时间线。")
        times = [f.get("timestamp") if isinstance(f, dict) else None for f in frames]
        if any(type(t) is not int or t < 0 for t in times) or len(set(times)) != len(times):
            raise ClientError("时间线帧的时间戳缺失或重复。")
        return game, player, sorted(frames, key=lambda f: f["timestamp"])


def review_match(game, player, frames, opponent_id, allow_solo):
    opponent = find_opponent(game, player, opponent_id, allow_solo=allow_solo)
    try:
        minutes = snapshots(
            {"frames": frames}, player["participantId"], opponent["participantId"] if opponent else None
        )
        points, events = gold_series(game, player, opponent, frames)
        roster = [
            MatchParticipant(participant_id=p["participantId"], champion_id=p.get("championId") or None,
                             team_id=p.get("teamId"), is_player=p["participantId"] == player["participantId"],
                             position=position(p), performance=_safe_performance(p),
                             spell1_id=_int_or_none(p.get("spell1Id")),
                             spell2_id=_int_or_none(p.get("spell2Id")),
                             perk_ids=extract_perk_ids(p),
                             augment_ids=extract_augment_ids(p))
            for p in participants(game) if p.get("participantId")
        ]
        return Match(match_id=str(game["gameId"]), server=game.get("platformId") or "国服客户端",
                     patch=game.get("gameVersion") or "unknown", frames=minutes,
                     player_id=player["participantId"],
                     comparison_id=opponent["participantId"] if opponent else None,
                     player_champion_id=player.get("championId"),
                     opponent_champion_id=opponent.get("championId") if opponent else None,
                     player_position=position(player), opponent_position=position(opponent) if opponent else None,
                     queue_id=game.get("queueId") if game.get("queueId") is not None else game.get("queue_id"),
                     game_mode=game.get("gameMode") if game.get("gameMode") is not None else game.get("game_mode"),
                     map_id=game.get("mapId") if game.get("mapId") is not None else game.get("map_id"),
                     game_type=game.get("gameType") if game.get("gameType") is not None else game.get("game_type"),
                     player_performance=performance(player),
                     opponent_performance=performance(opponent) if opponent else None,
                     gold_points=points, key_events=events, participants=roster)
    except (ValidationError, KeyError, TypeError, AttributeError):
        raise ClientError("客户端对局时间线字段不完整。") from None


def participants(game):
    return [p for p in game.get("participants") or [] if isinstance(p, dict)]


def extract_augment_ids(p: dict) -> list[int]:
    """从 LCU 赛后 stats.playerAugment1~6 提取本局已选强化 ID（0 为未选，顺序即选取顺序）。"""
    existing = p.get("augment_ids")
    if isinstance(existing, list):
        vals = [v for v in existing if type(v) is int and v > 0]
        if vals:
            return vals[:6]
    stats = p.get("stats") if isinstance(p.get("stats"), dict) else {}
    out = []
    for i in range(1, 7):
        value = stats.get(f"playerAugment{i}", p.get(f"playerAugment{i}"))
        if type(value) is int and value > 0:
            out.append(value)
    return out[:6]


def gold_series(game, player, opponent, frames):
    sides = {team: {str(p["participantId"]) for p in participants(game) if p.get("teamId") == team}
             for team in (100, 200)}
    own_team = player.get("teamId")
    complete_roster = own_team in sides and all(len(ids) == 5 for ids in sides.values())
    points, events = [], []
    for f in frames:
        entries = f.get("participantFrames") or {}
        if isinstance(entries, list):
            entries = {str(p["participantId"]): p for p in entries if isinstance(p, dict) and "participantId" in p}
        gold = {
            k: p["totalGold"] for k, p in entries.items() if isinstance(p, dict) and type(p.get("totalGold")) is int
        }
        team_delta = personal_delta = None
        if complete_roster and all(ids <= gold.keys() for ids in sides.values()):
            enemy_team = 200 if own_team == 100 else 100
            team_delta = sum(gold[k] for k in sides[own_team]) - sum(gold[k] for k in sides[enemy_team])
        own_id = str(player["participantId"])
        if opponent and own_id in gold and str(opponent["participantId"]) in gold:
            personal_delta = gold[own_id] - gold[str(opponent["participantId"])]
        if type(f.get("timestamp")) is int:
            points.append(GoldPoint(timestamp_ms=f["timestamp"], team_delta=team_delta, personal_delta=personal_delta))
        for e in f.get("events") or []:
            if (
                isinstance(e, dict)
                and e.get("type") in {"CHAMPION_KILL", "BUILDING_KILL", "ELITE_MONSTER_KILL"}
                and type(e.get("timestamp")) is int
            ):
                target = e.get("towerType") or e.get("buildingType") or e.get("monsterSubType") or e.get("monsterType")
                events.append(
                    GameEvent(
                        timestamp_ms=e["timestamp"],
                        kind=e["type"],
                        killer_id=e.get("killerId") or None,
                        victim_id=e.get("victimId") or None,
                        assisting_ids=e.get("assistingParticipantIds") or [],
                        team_id=e.get("teamId") or None,
                        position=e.get("position"),
                        target=target,
                        lane_type=e.get("laneType") or None,
                        monster_type=e.get("monsterType") or None,
                        monster_subtype=e.get("monsterSubType") or None,
                        building_type=e.get("buildingType") or None,
                        tower_type=e.get("towerType") or None,
                    )
                )
    return points, events


def find_player(game, puuid):
    ids = {i.get("participantId") for i in game.get("participantIdentities") or []
           if isinstance(i, dict) and isinstance(i.get("player"), dict) and i["player"].get("puuid") == puuid}
    return next((p for p in participants(game) if p.get("puuid") == puuid or p.get("participantId", 0) in ids), None)


def summary(game, puuid):
    players = participants(game)
    # The current-account history projection often includes only the requested player.
    player = find_player(game, puuid) or (players[0] if len(players) == 1 else {})
    stats = player.get("stats") or player
    return {"game_id": game["gameId"], "started_at": game.get("gameCreationDate") or game.get("gameCreation"),
            "queue_id": game.get("queueId"), "game_mode": game.get("gameMode"),
            "map_id": game.get("mapId"), "game_type": game.get("gameType"),
            "champion_id": player.get("championId"), "win": stats.get("win"),
            "kills": stats.get("kills"), "deaths": stats.get("deaths"), "assists": stats.get("assists")}


def performance(player):
    stats = player.get("stats") or {}
    if not stats:
        return None
    return PlayerPerformance(
        gold_earned=stats.get("goldEarned"),
        damage_to_champions=stats.get("totalDamageDealtToChampions"),
        damage_taken=stats.get("totalDamageTaken"),
        vision_score=stats.get("visionScore"),
        wards_placed=stats.get("wardsPlaced"),
        wards_killed=stats.get("wardsKilled"),
        time_ccing_others=stats.get("timeCCingOthers"),
        total_heal=stats.get("totalHeal"),
        minions_killed=stats.get("totalMinionsKilled"),
        jungle_minions_killed=stats.get("neutralMinionsKilled"),
    )


def _safe_performance(player):
    """某位选手的赛后统计异常时只丢失他的对比数据，不影响整局复盘。"""
    try:
        return performance(player)
    except (ValidationError, TypeError, ValueError):
        return None


def position(player):
    # timeline.lane 是旧版活动区域估算（会把上单科加斯标成 JUNGLE），不能冒充正式分路。
    for key in ("teamPosition", "individualPosition"):
        if player.get(key) in {"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"}:
            return player[key]
    return None


def find_opponent(game, player, requested, *, allow_solo=False):
    enemies = [p for p in participants(game) if p.get("teamId") and player.get("teamId")
               and p["teamId"] != player["teamId"] and p.get("participantId")]
    if requested is not None:
        candidates = [p for p in enemies if p["participantId"] == requested]
    else:
        role = position(player)
        candidates = [p for p in enemies if role and position(p) == role]
    if len(candidates) != 1:
        if requested is None and allow_solo:
            return None
        choices = ", ".join(f"{p['participantId']} (英雄 {p.get('championId', '?')})" for p in enemies)
        raise ClientError(f"对位无法确认，请用 --opponent-id 指定敌方参赛编号。候选：{choices or '无'}")
    return candidates[0]


def snapshots(timeline, player_id, opponent_id):
    frames = []
    for frame in timeline.get("frames") or []:
        if not isinstance(frame, dict):
            continue
        time = frame.get("timestamp")
        if type(time) is not int:
            continue
        minute = round(time / 60000)
        # Ignore end-of-game partial minutes, including a second record near a tick.
        if not 1 <= minute <= 120 or abs(time - minute * 60000) > 1000:
            continue
        entries = frame.get("participantFrames")
        if isinstance(entries, list):
            entries = {str(p["participantId"]): p for p in entries if isinstance(p, dict) and p.get("participantId")}
        if not isinstance(entries, dict):
            continue
        own_stats = entries.get(str(player_id)) or {}
        other_stats = (entries.get(str(opponent_id)) or {}) if opponent_id is not None else {}
        own = own_stats.get("totalGold")
        other = other_stats.get("totalGold")
        if type(own) is int and (opponent_id is None or type(other) is int):
            if not frames or frames[-1].minute != minute:
                all_states = {}
                for pid_key, entry in entries.items():
                    if not isinstance(entry, dict):
                        continue
                    all_states[str(pid_key)] = ParticipantFrameState(
                        position=_position_or_none(entry.get("position")),
                        level=_int_or_none(entry.get("level")),
                        total_gold=_int_or_none(entry.get("totalGold")),
                        current_gold=_int_or_none(entry.get("currentGold")),
                        lane_cs=_int_or_none(entry.get("minionsKilled")),
                        jungle_cs=_int_or_none(entry.get("jungleMinionsKilled")),
                    )
                frames.append(Frame(
                    minute=minute, player_gold=own, opponent_gold=other if opponent_id is not None else None,
                    timestamp_ms=time, current_gold=own_stats.get("currentGold"),
                    level=own_stats.get("level"), xp=own_stats.get("xp"),
                    lane_cs=own_stats.get("minionsKilled"), jungle_cs=own_stats.get("jungleMinionsKilled"),
                    position=own_stats.get("position"),
                    participants_state=all_states,
                    opponent_current_gold=other_stats.get("currentGold"),
                    opponent_level=other_stats.get("level"),
                    opponent_xp=other_stats.get("xp"),
                    opponent_lane_cs=other_stats.get("minionsKilled"),
                    opponent_jungle_cs=other_stats.get("jungleMinionsKilled")))
    if not frames:
        raise ClientError("该局没有可用的双方分钟经济快照；可用 history 查看赛后战绩。")
    return frames
