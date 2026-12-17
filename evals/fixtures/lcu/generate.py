"""Generate the deterministic synthetic LCU fixture set in this directory.

The fixture mimics the LCU responses consumed by sync_recent, review,
trends, training goals, comparison and weekly reports. Values are fixed so
tests can assert exact deltas: 900003@15m is -450 gold, 900001@10m CS is -15,
etc. Run ``python evals/fixtures/lcu/generate.py`` to rebuild.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUUID = "reflow-fixture-puuid-0001"
PLATFORM = "HN1"
PATCH = "16.22.836.1077"
TEAM_CHAMPIONS = [875, 64, None, 222, 147]
ENEMY_CHAMPIONS = [58, 121, None, 202, 518]
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]

GAMES = [
    {
        "game_id": 900001, "created": "2026-11-10T12:00:00.000Z", "win": True,
        "player_champion": 103, "opponent_champion": 157, "deaths": [4, 12],
        "gold_anchors": [(0, 500, 500), (10, 3200, 3350), (15, 4750, 5000), (20, 6400, 6600)],
        "cs10": (70, 85), "hoard": False,
    },
    {
        "game_id": 900002, "created": "2026-11-11T12:00:00.000Z", "win": False,
        "player_champion": 103, "opponent_champion": 238, "deaths": [3, 6, 9, 13, 17],
        "gold_anchors": [(0, 500, 500), (10, 3300, 3420), (15, 4700, 5100), (20, 6200, 6700)],
        "cs10": (76, 84), "hoard": True,
    },
    {
        "game_id": 900003, "created": "2026-11-12T12:00:00.000Z", "win": True,
        "player_champion": 157, "opponent_champion": 103, "deaths": [2, 5, 8, 11, 14, 18],
        "gold_anchors": [(0, 500, 500), (10, 3150, 3400), (15, 6000, 6450), (20, 8000, 8300)],
        "cs10": (60, 82), "hoard": True,
    },
]


def _interp(anchors, minute, index):
    for (left_m, *left_v), (right_m, *right_v) in zip(anchors, anchors[1:]):
        if left_m <= minute <= right_m:
            if minute == left_m:
                return left_v[index]
            ratio = (minute - left_m) / (right_m - left_m)
            return round(left_v[index] + (right_v[index] - left_v[index]) * ratio)
    return anchors[-1][index + 1]


def _cs_curve(target10):
    return {minute: (round(target10 * minute / 10) if minute <= 10
                     else target10 + (minute - 10) * 7) for minute in range(21)}


def _other_gold(participant_id, minute):
    return 500 + minute * 330 + (participant_id * 37) % 200


def _current_gold(game, participant_id, minute):
    if participant_id == 3:
        if game["hoard"] and 12 <= minute <= 15:
            return 1500 + 50 * (minute - 12)
        return 200 + ((minute * 137 + 31) % 800)
    if participant_id == 8 and game["hoard"] and 12 <= minute <= 15:
        return 900 + 20 * minute
    return 200 + ((minute * 113 + participant_id * 53) % 800)


def build_game(spec):
    player_cs, enemy_cs = spec["cs10"]
    player_curve, enemy_curve = _cs_curve(player_cs), _cs_curve(enemy_cs)
    participants = []
    for participant_id in range(1, 11):
        team_id = 100 if participant_id <= 5 else 200
        slot = (participant_id - 1) % 5
        champion_id = TEAM_CHAMPIONS[slot] if team_id == 100 else ENEMY_CHAMPIONS[slot]
        if participant_id == 3:
            champion_id = spec["player_champion"]
        if participant_id == 8:
            champion_id = spec["opponent_champion"]
        is_player = participant_id == 3
        deaths = len(spec["deaths"]) if is_player else 3 + slot
        kills = 4 if team_id == 100 else 5
        gold20 = (_interp(spec["gold_anchors"], 20, 0 if participant_id == 3 else 1)
                  if participant_id in {3, 8} else _other_gold(participant_id, 20))
        cs20 = (player_curve[20] if participant_id == 3 else enemy_curve[20]
                if participant_id == 8 else 100 + slot * 15)
        participant = {
            "participantId": participant_id, "teamId": team_id,
            "championId": champion_id, "teamPosition": ROLES[slot],
            "individualPosition": ROLES[slot],
            "stats": {
                "win": spec["win"] and team_id == 100,
                "kills": kills, "deaths": deaths, "assists": 6,
                "goldEarned": gold20, "totalDamageDealtToChampions": 9000 + slot * 1200,
                "totalDamageTaken": 11000 + slot * 900, "visionScore": 18 + slot * 4,
                "wardsPlaced": 9 + slot, "wardsKilled": 3,
                "timeCCingOthers": 12 + slot, "totalHeal": 300,
                "totalMinionsKilled": cs20, "neutralMinionsKilled": 0,
            },
        }
        if is_player:
            participant["puuid"] = PUUID
        participants.append(participant)
    return {
        "gameId": spec["game_id"], "platformId": PLATFORM, "gameVersion": PATCH,
        "gameCreationDate": spec["created"], "queueId": 420, "participants": participants,
        "participantIdentities": [
            {"participantId": 3, "player": {"puuid": PUUID, "gameName": "ReflowFixture"}}
        ],
    }


def build_timeline(spec):
    player_curve, enemy_curve = _cs_curve(spec["cs10"][0]), _cs_curve(spec["cs10"][1])
    deaths_by_minute = {}
    for minute in spec["deaths"]:
        deaths_by_minute.setdefault(minute, []).append({
            "type": "CHAMPION_KILL", "timestamp": minute * 60000, "killerId": 8,
            "victimId": 3, "assistingParticipantIds": [7],
            "position": {"x": 7000, "y": 7000},
        })
    if spec["game_id"] == 900003:
        deaths_by_minute.setdefault(13, []).append({
            "type": "BUILDING_KILL", "timestamp": 13 * 60000, "killerId": 3, "victimId": None,
            "assistingParticipantIds": [2, 4], "buildingType": "TOWER_BUILDING",
            "towerType": "OUTER_TURRET", "laneType": "MID_LANE",
            "position": {"x": 7885, "y": 7773},
        })
    frames = []
    for minute in range(21):
        entries = {}
        for participant_id in range(1, 11):
            slot = (participant_id - 1) % 5
            gold = (_interp(spec["gold_anchors"], minute, 0 if participant_id == 3 else 1)
                    if participant_id in {3, 8} else _other_gold(participant_id, minute))
            cs = (player_curve[minute] if participant_id == 3 else enemy_curve[minute]
                  if participant_id == 8 else 95 + slot * 14 + minute * 6)
            entries[str(participant_id)] = {
                "participantId": participant_id,
                "totalGold": gold,
                "currentGold": _current_gold(spec, participant_id, minute),
                "level": min(18, 1 + minute * 4 // 5),
                "xp": minute * 600,
                "minionsKilled": cs,
                "jungleMinionsKilled": 0,
            }
        frames.append({"timestamp": minute * 60000, "participantFrames": entries,
                       "events": deaths_by_minute.get(minute, [])})
    return {"frames": frames}


def main():
    games = [build_game(spec) for spec in GAMES]
    timelines = {spec["game_id"]: build_timeline(spec) for spec in GAMES}
    (ROOT / "games").mkdir(exist_ok=True)
    (ROOT / "timelines").mkdir(exist_ok=True)
    account = {"puuid": PUUID, "gameName": "ReflowFixture", "tagLine": "CN1",
               "summonerLevel": 88}
    (ROOT / "account.json").write_text(json.dumps(account, ensure_ascii=False, indent=2) + "\n", "utf-8")
    # LCU history is newest first.
    newest_first = list(reversed(games))
    (ROOT / "history.json").write_text(
        json.dumps({"games": {"games": newest_first}}, ensure_ascii=False, indent=2) + "\n", "utf-8")
    for game in games:
        game_id = str(game["gameId"])
        (ROOT / "games" / f"{game_id}.json").write_text(
            json.dumps(game, ensure_ascii=False, indent=2) + "\n", "utf-8")
        (ROOT / "timelines" / f"{game_id}.json").write_text(
            json.dumps(timelines[game["gameId"]], ensure_ascii=False) + "\n", "utf-8")
    manifest = {
        "version": 1,
        "description": "Synthetic deterministic LCU responses for offline fixture replay.",
        "account_file": "account.json",
        "history_file": "history.json",
        "game_files": {str(game["gameId"]): f"games/{game['gameId']}.json" for game in games},
        "timeline_files": {str(game["gameId"]): f"timelines/{game['gameId']}.json" for game in games},
        "game_ids": [game["gameId"] for game in newest_first],
    }
    (ROOT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    main()
