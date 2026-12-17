from lol_agent.domain.review import Frame, GameEvent, GoldPoint, Match, MatchParticipant
from lol_agent.features.highlights.service import (
    build_recap_payload,
    extract_highlights,
    render_card_png,
)


def sample_match():
    return Match(
        match_id="unit-1", server="CN", patch="16.22",
        frames=[
            Frame(minute=1, player_gold=500, opponent_gold=500, timestamp_ms=60000,
                  lane_cs=10, jungle_cs=0, opponent_lane_cs=8, opponent_jungle_cs=0),
            Frame(minute=2, player_gold=900, opponent_gold=1000, timestamp_ms=120000,
                  lane_cs=20, jungle_cs=0, opponent_lane_cs=19, opponent_jungle_cs=0),
            Frame(minute=3, player_gold=1500, opponent_gold=1300, timestamp_ms=180000,
                  lane_cs=30, jungle_cs=0, opponent_lane_cs=26, opponent_jungle_cs=0),
        ],
        gold_points=[
            GoldPoint(timestamp_ms=60000, personal_delta=0),
            GoldPoint(timestamp_ms=120000, personal_delta=-100),
            GoldPoint(timestamp_ms=180000, personal_delta=200),
        ],
        key_events=[
            GameEvent(timestamp_ms=110000, kind="CHAMPION_KILL", killer_id=3, victim_id=6,
                      position={"x": 100, "y": 200}),
            GameEvent(timestamp_ms=115000, kind="CHAMPION_KILL", killer_id=6, victim_id=3),
            GameEvent(timestamp_ms=175000, kind="ELITE_MONSTER_KILL", killer_id=3,
                      target="FIRE_DRAGON", position={"x": 9866, "y": 4418}),
        ],
        player_id=3,
        comparison_id=6,
        player_champion_id=103,
        opponent_champion_id=157,
        participants=[
            MatchParticipant(participant_id=3, champion_id=103, team_id=100, is_player=True,
                             position="MIDDLE"),
            MatchParticipant(participant_id=6, champion_id=157, team_id=200, position="MIDDLE"),
        ],
    )


def test_extract_highlights_is_deterministic_and_marks_metadata_only():
    match = sample_match()
    first = extract_highlights(match, limit=5)
    second = extract_highlights(match, limit=5)

    assert first["windows"] == second["windows"]
    assert first["evidence_ids"] == second["evidence_ids"]
    assert first["sources"] == second["sources"]
    assert first["count"] == len(first["windows"]) == 3
    assert [window["rank"] for window in first["windows"]] == [1, 2, 3]
    assert first["media"]["video_available"] is False
    assert first["media"]["replay_file_available"] is False
    assert first["media"]["kind"] == "metadata_only"
    assert "视频" in first["media"]["note"]
    assert first["data_policy"] == "deterministic_cache_only"
    assert first["limitations"]

    by_kind = {window["kind"]: window for window in first["windows"]}
    assert {"skirmish", "objective", "gold_crossing"} <= by_kind.keys()
    skirmish = by_kind["skirmish"]
    assert (skirmish["start_ms"], skirmish["end_ms"]) == (105000, 120000)
    assert skirmish["anchor_ms"] == 110000
    assert skirmish["event_counts"] == {"CHAMPION_KILL": 2}
    assert len(skirmish["events"]) == 2
    assert skirmish["player_involved"] is True
    assert "记录到 2 个关键事件" in skirmish["reason"]
    assert "因为" not in skirmish["reason"] and "导致" not in skirmish["reason"]
    assert "unit-1@event-1" in skirmish["evidence"]
    assert "unit-1@event-2" in skirmish["evidence"]

    objective = by_kind["objective"]
    assert objective["title"] == "大型资源 · FIRE_DRAGON"
    assert (objective["start_ms"], objective["end_ms"], objective["anchor_ms"]) == (170000, 180000, 175000)
    assert "unit-1@event-3" in objective["evidence"]
    assert objective["evidence"][-1].startswith("unit-1@") and objective["evidence"][-1].endswith("m")

    crossing = by_kind["gold_crossing"]
    assert (crossing["start_ms"], crossing["end_ms"]) == (120000, 180000)
    assert crossing["gold"] == {"scope": "personal", "before": -100, "after": 200, "change": 300}
    assert "unit-1@gold-timeline" in crossing["evidence"]
    for source in crossing["evidence"]:
        assert source in first["sources"]

    limited = extract_highlights(match, limit=1)
    assert limited["count"] == 1
    assert limited["windows"][0]["rank"] == 1
    assert limited["windows"][0]["id"] == first["windows"][0]["id"]
    assert limited["total_candidates"] == 3


def test_extract_highlights_without_data_does_not_fabricate_windows():
    empty = Match(match_id="empty-1", server="CN", patch="16.22", frames=[])
    payload = extract_highlights(empty)
    assert payload["count"] == 0 and payload["windows"] == []
    assert payload["evidence_ids"] == []
    assert any("未生成推测" in item for item in payload["limitations"])
    assert payload["media"]["kind"] == "metadata_only"


def test_recap_payload_summarizes_fixture_like_match_and_evidence():
    match = sample_match()
    recap = build_recap_payload(match, history_row={
        "win": True, "kills": 2, "deaths": 1, "assists": 0,
    })
    assert recap["result"] == "胜利" and recap["win"] is True
    assert recap["champion_id"] == 103 and recap["opponent_champion_id"] == 157
    assert recap["champion"]["label"] == "英雄 103"
    assert recap["kda"] == {"kills": 2, "deaths": 1, "assists": 0, "ratio": 2.0}
    assert recap["cs"] == 30
    assert recap["duration_ms"] == 180000 and recap["duration_label"] == "03:00"
    metrics = {item["key"]: item for item in recap["metrics"]}
    assert metrics["kda"]["text"] == "2 / 1 / 0"
    assert metrics["deaths"]["value"] == 1
    assert metrics["gold_delta_3"]["value"] == 200
    assert recap["top_highlights"] == extract_highlights(match, limit=3)["windows"]
    assert "unit-1@summary" in recap["evidence_ids"]
    assert "unit-1@deaths" in recap["evidence_ids"]
    assert "unit-1@gold-timeline" in recap["evidence_ids"]
    assert all(source in recap["sources"] for source in recap["evidence_ids"])
    assert recap["media"]["video_available"] is False
    assert recap["media"]["kind"] == "metadata_only"
    assert recap["limitations"]

    # Without a history row the deterministic event log still yields a factual KDA.
    fallback = build_recap_payload(match, history_row={})
    assert fallback["kda"]["kills"] == 1 and fallback["kda"]["deaths"] == 1
    assert fallback["kda"]["assists"] == 0


def test_recap_png_renders_light_theme_card():
    match = sample_match()
    recap = build_recap_payload(match, history_row={"win": True, "kills": 2, "deaths": 1, "assists": 0})
    image = render_card_png(recap)
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(image)) as card:
        assert card.format == "PNG"
        assert card.width == 1200 and card.height > 600
        corner = card.convert("RGB").getpixel((10, card.height - 4))
        assert corner[0] > 200 and corner[1] > 200  # light canvas corner
