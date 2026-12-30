import httpx
import pytest

from lol_agent.data_sources.cn.lcu import ClientError, LeagueClient, credentials, find_opponent, position, review_match


def test_history_and_selected_opponent():
    player = {"participantId": 3, "teamId": 100, "championId": 222, "stats": {"win": False, "kills": 0}}
    game = {"gameId": 42, "platformId": "HN1", "gameVersion": "16.22",
            "participants": [player, {"participantId": 7, "teamId": 200, "championId": 157}],
            "participantIdentities": [{"participantId": 3, "player": {"puuid": "test-account"}}]}
    frames = [{"timestamp": 900015, "participantFrames": {"3": {"totalGold": 4500}, "7": {"totalGold": 5000}}}]
    responses = {"/lol-summoner/v1/current-summoner": {"puuid": "test-account"},
                 "/lol-match-history/v1/games/42": game,
                 "/lol-match-history/v1/game-timelines/42": {"frames": frames},
                 "/lol-match-history/v1/products/lol/test-account/matches": {"games": {"games": [game]}}}

    def respond(request):
        if request.url.path.endswith("matches"):
            assert request.url.params["begIndex"] == "0"
        return httpx.Response(200, json=responses[request.url.path])

    with httpx.Client(base_url="https://127.0.0.1", transport=httpx.MockTransport(respond)) as http:
        client = LeagueClient(http)
        assert client.history(1)[0]["win"] is False
        with pytest.raises(ClientError, match="opponent-id"):
            client.match(42)
        selected = client.match(42, 7)
        assert selected.lane_gold(15) == -500
        assert selected.player_champion_id == 222
        assert selected.opponent_champion_id == 157
        latest = client.latest_match()
        assert latest.match_id == "42"
        assert latest.frames[0].player_gold == 4500
        assert latest.lane_gold(15) is None


def test_stale_auth_and_redaction(tmp_path):
    path = tmp_path / "lockfile"
    path.write_text("LeagueClient:1:12345:private-test-only:https", encoding="utf-8")
    assert "private-test-only" not in repr(credentials(path))
    with httpx.Client(base_url="https://127.0.0.1", transport=httpx.MockTransport(
            lambda request: httpx.Response(401, text="sensitive body"))) as http:
        with pytest.raises(ClientError, match="拒绝认证"):
            LeagueClient(http).history(1)
    path.write_text("", encoding="utf-8")
    with pytest.raises(ClientError):
        credentials(path)


def test_bottom_role_aliases_find_support_opponent():
    player = {"participantId": 5, "teamId": 100, "championId": 147, "teamPosition": "UTILITY"}
    enemy_support = {"participantId": 10, "teamId": 200, "championId": 518, "teamPosition": "UTILITY"}
    enemy_carry = {"participantId": 9, "teamId": 200, "championId": 222, "teamPosition": "BOTTOM"}
    game = {"participants": [player, enemy_support, enemy_carry]}
    assert position(player) == "UTILITY"
    assert position(enemy_support) == "UTILITY"
    assert position(enemy_carry) == "BOTTOM"
    assert find_opponent(game, player, None) == enemy_support


def test_timeline_lane_alone_is_not_used_to_guess_position_or_opponent():
    # timeline.lane 会把带传送的上单标成 JUNGLE；没有官方 teamPosition 时宁可空缺也不猜对位。
    player = {"participantId": 1, "teamId": 100, "championId": 31, "spell1Id": 12,
              "timeline": {"lane": "JUNGLE", "role": "NONE"}}
    enemy_a = {"participantId": 6, "teamId": 200, "championId": 2,
               "timeline": {"lane": "JUNGLE", "role": "NONE"}}
    enemy_b = {"participantId": 7, "teamId": 200, "championId": 9,
               "timeline": {"lane": "JUNGLE", "role": "NONE"}}
    game = {"participants": [player, enemy_a, enemy_b]}
    assert position(player) is None
    assert find_opponent(game, player, None, allow_solo=True) is None


def test_snapshot_keeps_opponent_fields_and_roster_stats():
    player = {"participantId": 3, "teamId": 100, "championId": 103, "teamPosition": "MIDDLE",
              "stats": {"goldEarned": 9000, "visionScore": 40, "totalMinionsKilled": 150,
                        "neutralMinionsKilled": 4}}
    opponent = {"participantId": 7, "teamId": 200, "championId": 157, "teamPosition": "MIDDLE",
                "stats": {"goldEarned": 9500, "visionScore": 25}}
    game = {"gameId": 44, "platformId": "HN1", "gameVersion": "16.22",
            "participants": [player, opponent]}
    frames = [{"timestamp": 600000, "participantFrames": {
        "3": {"totalGold": 3200, "currentGold": 900, "level": 9, "xp": 6000,
              "minionsKilled": 90, "jungleMinionsKilled": 2, "position": {"x": 7000, "y": 7000}},
        "7": {"totalGold": 3150, "currentGold": 1200, "level": 10, "xp": 6600,
              "minionsKilled": 84, "jungleMinionsKilled": 0}}}]
    match = review_match(game, player, frames, 7, False)
    frame = match.frames[0]
    assert match.player_id == 3
    assert (frame.level, frame.opponent_level) == (9, 10)
    assert (frame.total_cs, frame.opponent_total_cs) == (92, 84)
    assert frame.opponent_current_gold == 1200
    roster = {entry.participant_id: entry for entry in match.participants}
    assert roster[3].position == "MIDDLE"
    assert roster[3].performance.gold_earned == 9000
    assert roster[7].performance.vision_score == 25


def test_role_performance_from_client_stats():
    player = {"participantId": 5, "teamId": 100, "championId": 147, "teamPosition": "UTILITY",
              "stats": {"visionScore": 84, "wardsPlaced": 33, "wardsKilled": 9,
                        "timeCCingOthers": 37, "totalDamageDealtToChampions": 12332,
                        "totalDamageTaken": 17500, "goldEarned": 8744,
                        "totalMinionsKilled": 20, "neutralMinionsKilled": 0}}
    opponent = {"participantId": 10, "teamId": 200, "championId": 518, "teamPosition": "UTILITY",
                "stats": {"visionScore": 56, "wardsPlaced": 30, "wardsKilled": 6,
                          "timeCCingOthers": 62, "totalDamageDealtToChampions": 14235}}
    game = {"gameId": 43, "platformId": "HN1", "gameVersion": "16.22",
            "participants": [player, opponent]}
    frames = [{"timestamp": 900000, "participantFrames": {
        "5": {"totalGold": 4708}, "10": {"totalGold": 5345}},
        "events": [{"type": "BUILDING_KILL", "timestamp": 900100, "killerId": 5,
                    "assistingParticipantIds": [10], "buildingType": "TOWER_BUILDING",
                    "towerType": "OUTER_TURRET", "laneType": "BOT_LANE",
                    "position": {"x": 13866, "y": 4505}}]}]
    match = review_match(game, player, frames, None, False)
    assert match.player_position == "UTILITY"
    assert match.opponent_position == "UTILITY"
    assert match.comparison_id == 10
    assert match.player_performance.vision_score == 84
    assert match.player_performance.wards_placed == 33
    assert match.player_performance.time_ccing_others == 37
    assert match.opponent_performance.vision_score == 56
    assert match.lane_gold(15) == -637
    event = match.key_events[0]
    assert event.killer_id == 5
    assert event.assisting_ids == [10]
    assert event.target == "OUTER_TURRET"
    assert event.lane_type == "BOT_LANE"
    assert event.position == {"x": 13866, "y": 4505}
