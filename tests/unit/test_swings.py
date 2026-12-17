from lol_agent.domain.review import Match
from lol_agent.domain.swings import analyze
from lol_agent.features.review.analysis import evidence_sources


def test_ties_gaps_and_partial_end():
    pairs = [(0, 0), (60000, -100), (120000, 0), (180020, 30), (300000, -80),
             (360000, None), (420000, 100), (445000, -20)]
    match = Match(match_id="case", server="CN", patch="1", frames=[],
                  gold_points=[{"timestamp_ms": t, "team_delta": d} for t, d in pairs],
                  key_events=[{"timestamp_ms": 60000, "kind": "CHAMPION_KILL"},
                              {"timestamp_ms": 180020, "kind": "BUILDING_KILL"}])
    result = analyze(match, "auto")
    assert result["scope"] == "team"
    assert [(s["start_ms"], s["end_ms"]) for s in result["crossings"]] == [(60000, 180020), (420000, 445000)]
    assert result["crossings"][0]["events"] == {"BUILDING_KILL": 1}
    assert result["crossings"][0]["replay_clip"]["anchor_event"]["timestamp_ms"] == 180020
    assert result["crossings"][1]["replay_clip"] is None
    assert "error" in analyze(match, "personal")


def test_event_details_include_actors_positions_and_targets():
    match = Match(
        match_id="events", server="CN", patch="1", frames=[],
        participants=[
            {"participant_id": 5, "champion_id": 147, "team_id": 100, "is_player": True},
            {"participant_id": 10, "champion_id": 518, "team_id": 200},
            {"participant_id": 9, "champion_id": 222, "team_id": 200},
        ],
        gold_points=[
            {"timestamp_ms": 0, "team_delta": 100},
            {"timestamp_ms": 60000, "team_delta": -100},
            {"timestamp_ms": 120000, "team_delta": 100},
        ],
        key_events=[
            {"timestamp_ms": 30000, "kind": "CHAMPION_KILL", "killer_id": 10,
             "victim_id": 5, "assisting_ids": [9], "position": {"x": 12139, "y": 2005}},
            {"timestamp_ms": 90000, "kind": "BUILDING_KILL", "killer_id": 5,
             "target": "OUTER_TURRET", "lane_type": "BOT_LANE", "position": {"x": 13866, "y": 4505}},
        ],
    )
    result = analyze(match, "auto")
    first, second = result["crossings"]
    assert first["event_details"][0]["killer_id"] == 10
    assert first["event_details"][0]["assisting_ids"] == [9]
    assert "10 号(英雄 518) 击杀 玩家(英雄 147)" in first["event_details"][0]["text"]
    assert first["replay_clip"]["start_ms"] == 26_000
    assert first["replay_clip"]["end_ms"] == 38_000
    assert first["replay_clip"]["duration_ms"] == 12_000
    assert first["replay_clip"]["anchor_event"]["kind"] == "CHAMPION_KILL"
    assert second["replay_clip"]["anchor_event"]["kind"] == "BUILDING_KILL"
    assert "建筑摧毁" in second["replay_clip"]["anchor_label"]
    assert "(12139,2005)" in first["event_details"][0]["text"]
    assert "OUTER_TURRET" in second["event_details"][0]["text"]
    assert "BOT_LANE" in second["event_details"][0]["text"]
    assert "原始事件" in result["text"]
    assert result["largest_event_details"]
    sources = evidence_sources({"evidence": [{"tool": "gold_swings", **result}]})
    assert "原始事件" in sources["events@gold-timeline"]
    assert "10 号(英雄 518) 击杀 玩家(英雄 147)" in sources["events@gold-timeline"]
