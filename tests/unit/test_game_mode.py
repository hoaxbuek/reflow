import json
from pathlib import Path

import pytest

from lol_agent.core.config import ContextConfig
from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.data_sources.cn.timeline import _review_match_from
from lol_agent.domain.game_mode import aram_review_context, describe_mode, mode_statement
from lol_agent.domain.review import GameEvent, GoldPoint, Match, MatchParticipant, PlayerPerformance
from lol_agent.features.review.analysis import interpret
from lol_agent.features.review.citations import grounded_quantities
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.rag.retrieval import load_review_notes, search as search_notes_index
from lol_agent.tools.registry import review_tools


@pytest.mark.parametrize(("kwargs", "expected"), [
    ({"queue_id": 2400, "game_mode": "KIWI", "map_id": 12}, ("aram", "大乱斗模式", "海克斯大乱斗", False)),
    ({"queue_id": 420}, ("ranked", "排位模式", "单双排", True)),
    ({"queue_id": 440}, ("ranked", "排位模式", "灵活组排", True)),
    ({"queue_id": 400}, ("normal", "匹配模式", "普通征召", True)),
    ({"queue_id": 490}, ("normal", "匹配模式", "快速匹配", True)),
    ({"queue_id": 450}, ("aram", "大乱斗模式", "极地大乱斗", False)),
    ({"map_id": 12, "game_mode": "KIWI"}, ("aram", "大乱斗模式", "极地大乱斗", False)),
    ({"map_id": 11, "game_mode": "CLASSIC"}, ("normal", "匹配模式", "普通匹配", True)),
    ({"game_type": "CUSTOM_GAME", "queue_id": 0}, ("custom", "自定义", "自定义对局", False)),
    ({"queue_id": 1700}, ("special", "特殊模式", "斗魂竞技场", False)),
    ({"queue_id": 99999}, ("unknown", "未识别模式", "队列 99999", None)),
])
def test_describe_mode(kwargs, expected):
    info = describe_mode(**kwargs)
    assert (info["key"], info["label"], info["name"], info["lane_based"]) == expected


def test_lcu_match_preserves_mode_fields():
    game = {
        "gameId": 24001, "queueId": 2400, "gameMode": "KIWI", "mapId": 12,
        "gameType": "MATCHED_GAME", "platformId": "HN1", "gameVersion": "16.24",
        "participants": [
            {"participantId": 1, "puuid": "me", "teamId": 100, "championId": 221},
            {"participantId": 6, "teamId": 200, "championId": 157},
        ],
        "participantIdentities": [{"participantId": 1, "player": {"puuid": "me"}}],
    }
    frames = [{"timestamp": 600_000, "participantFrames": {
        "1": {"totalGold": 7000}, "6": {"totalGold": 6800},
    }}]

    match = review_match(game, game["participants"][0], frames, None, True)

    assert (match.queue_id, match.game_mode, match.map_id, match.game_type) == (2400, "KIWI", 12, "MATCHED_GAME")


def test_interpretation_receives_mode_context_without_turning_it_into_source():
    from langchain_core.messages import AIMessageChunk

    match = Match(
        match_id="ARAM-CTX", server="HN1", patch="16.24", queue_id=2400,
        game_mode="KIWI", map_id=12,
        frames=[{"minute": 10, "player_gold": 7000, "timestamp_ms": 600_000}],
    )
    lane = review_tools(match, [], None).invoke("lane_gold", {"minute": 10})
    mode = lane["game_mode"]

    class CaptureChat:
        def stream(self, messages):
            self.content = json.loads(messages[-1].content)
            yield AIMessageChunk(content=f"本局按团队表现复盘 [{match.match_id}@10m]")

    chat = CaptureChat()
    answer = interpret(chat, {
        "trace": "mode-test", "request": {"question": "这局怎么复盘？", "match": match.model_dump()},
        "evidence": [{"tool": "lane_gold", "status": "ok", **lane}],
    }, on_token=lambda _: None)

    assert chat.content["game_mode"] == [mode["text"]]
    assert mode["source"] not in chat.content["sources"]
    assert answer.startswith("本局按团队表现复盘")


def test_aram_strategy_uses_personal_death_gaps_and_mode_only_notes():
    match = Match(
        match_id="ARAM-POLICY",
        server="HN1",
        patch="16.24",
        queue_id=2400,
        player_id=1,
        comparison_id=None,
        participants=[
            MatchParticipant(participant_id=1, team_id=100),
            MatchParticipant(participant_id=2, team_id=100),
            MatchParticipant(participant_id=6, team_id=200),
        ],
        frames=[{"minute": 5, "player_gold": 4000, "timestamp_ms": 300_000}],
        gold_points=[
            GoldPoint(timestamp_ms=300_000, team_delta=-500),
            GoldPoint(timestamp_ms=360_000, team_delta=-300),
        ],
        key_events=[
            GameEvent(timestamp_ms=60_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=90_000, kind="CHAMPION_KILL", killer_id=6, victim_id=2),
            GameEvent(timestamp_ms=120_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=150_000, kind="CHAMPION_KILL", killer_id=1, victim_id=6, assisting_ids=[2]),
        ],
        player_performance=PlayerPerformance(gold_earned=8000, damage_to_champions=12000, damage_taken=9000),
    )
    context = aram_review_context(match, describe_mode(queue_id=2400))
    assert "个人阵亡 2 次（全队阵亡 3 次）" in context["text"]
    assert "相邻两次阵亡间隔为 60 秒（单个间隔观测值，不直接代表长短好坏）" in context["text"]
    assert "75 秒" not in context["text"]

    notes = load_review_notes(Path("nonexistent-dir"))
    tools = review_tools(match, notes, None)
    found = tools.invoke("search_notes", {"query": "海克斯强化和阵亡交换怎么复盘？"})
    assert found["hits"] and all("aram_mayhem" in h["modes"] for h in found["hits"])
    assert found["knowledge_base_label"] == "海克斯大乱斗知识库"
    assert found["context"]["source"] == context["source"]
    source_text = found["context"]["text"]
    assert grounded_quantities(
        f"个人阵亡 {context['text'].split('个人阵亡 ')[1].split(' 次')[0]} 次 [{context['source']}]",
        {context["source"]: source_text},
        [context["source"]],
    )

    general = tools.invoke("search_notes", {"query": "这局该怎么复盘，最值得先改什么？"})
    assert general["hits"] and all("aram_mayhem" in h["modes"] for h in general["hits"])
    ranked = Match.model_validate(
        {**match.model_dump(), "queue_id": 440, "map_id": 11, "game_mode": "CLASSIC", "player_position": "BOTTOM"}
    )
    ranked_notes = review_tools(ranked, notes, None).invoke(
        "search_notes", {"query": "这局该怎么复盘，最值得先改什么？"}
    )
    assert ranked_notes["hits"] and "code" not in ranked_notes

    default_pool = search_notes_index(notes, "海克斯大乱斗", "general", None)
    assert all(not n.id.startswith("mode/") for n in default_pool)
    statements = [mode_statement(describe_mode(queue_id=q)) for q in (2400, 440, 400)]
    assert len(set(statements)) == 3


def test_cached_snake_case_mode_metadata_is_preserved():
    meta = {
        "game_id": "cached-aram", "player_id": 1, "queue_id": 2400,
        "game_mode": "KIWI", "map_id": 12, "game_type": "MATCHED_GAME",
        "platformId": "HN1", "gameVersion": "16.24",
        "participants": [{"participantId": 1, "teamId": 100, "championId": 221}],
    }
    frames = [{"timestamp": 600_000, "participantFrames": {"1": {"totalGold": 7000}}}]

    match = _review_match_from(meta, frames)

    assert (match.queue_id, match.game_mode, match.map_id, match.game_type) == (2400, "KIWI", 12, "MATCHED_GAME")


def test_aram_does_not_use_lane_opponent_or_question_lane_filter():
    match = Match(
        match_id="ARAM-1", server="HN1", patch="16.24", queue_id=2400,
        game_mode="KIWI", map_id=12, game_type="MATCHED_GAME",
        frames=[{"minute": 10, "player_gold": 7000, "opponent_gold": 6800, "timestamp_ms": 600_000}],
        comparison_id=6, player_performance=PlayerPerformance(gold_earned=12_000, damage_to_champions=20_000),
    )
    tools = review_tools(match, load_review_notes(Path("nonexistent-knowledge-dir")), None)

    lane = tools.invoke("lane_gold", {"minute": 10})
    assert "gold_delta" not in lane
    assert "大乱斗模式" in lane["text"]
    assert "非分路模式不使用分路对位差额" in lane["text"]

    notes = tools.invoke("search_notes", {"query": "这局中单经济和伤害怎么提升？"})
    assert notes["retrieval"]["position"] is None
    assert notes["retrieval"]["game_mode_key"] == "aram"
    assert notes["context"]["kind"] == "mode"
    assert notes["hits"] and all("aram_mayhem" in hit["modes"] for hit in notes["hits"])
    assert all(not hit["id"].startswith("role/") for hit in notes["hits"])
    assert notes["game_mode"]["key"] == "aram"
    packet = ContextPacket.build(
        ContextConfig(),
        "system", {"request": {"question": "这局怎么复盘？"}}, {}, {}, game_modes=[notes["game_mode"]["text"]],
    )
    assert json.loads(packet.content)["game_mode"] == [notes["game_mode"]["text"]]
    assert notes["game_mode"]["source"] not in packet.sources


def test_swing_facts_use_time_latest_gold_point_regardless_of_input_order():
    match = Match(
        match_id="SWING-ORDER", server="HN1", patch="26.24", queue_id=450,
        player_id=1, frames=[{"minute": 10, "player_gold": 8000}],
        gold_points=[
            {"timestamp_ms": 120_000, "team_delta": 3000},
            {"timestamp_ms": 60_000, "team_delta": -500},
            {"timestamp_ms": 90_000, "team_delta": 1000},
        ],
    )
    context = aram_review_context(match, describe_mode(queue_id=450))
    assert "末帧团队经济差 +3000 金币" in context["text"]
