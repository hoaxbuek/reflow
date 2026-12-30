import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessageChunk

from lol_agent.core.config import Settings
from lol_agent.domain.review import Match, Review
from lol_agent.features.review.analysis import interpret
from lol_agent.features.review.service import Service
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.tools.registry import review_tools


def _match(queue_id, game_mode="CLASSIC", map_id=11, position="MIDDLE", game_type="MATCHED_GAME"):
    return Match(
        match_id=f"FLOW-{queue_id or 0}", server="HN1", patch="16.24",
        queue_id=queue_id, game_mode=game_mode, map_id=map_id, game_type=game_type,
        player_id=1, comparison_id=6 if position else None, player_position=position,
        participants=[
            {"participant_id": 1, "team_id": 100, "champion_id": 103},
            {"participant_id": 6, "team_id": 200, "champion_id": 157},
        ],
        frames=[
            {"minute": 10, "player_gold": 5200, "opponent_gold": 5600, "level": 9,
             "lane_cs": 60, "timestamp_ms": 600_000},
            {"minute": 15, "player_gold": 8100, "opponent_gold": 8600, "level": 11,
             "lane_cs": 95, "timestamp_ms": 900_000},
        ],
        key_events=[
            {"timestamp_ms": 610_000, "kind": "CHAMPION_KILL", "killer_id": 1, "victim_id": 6},
            {"timestamp_ms": 640_000, "kind": "CHAMPION_KILL", "killer_id": 6, "victim_id": 1},
        ],
        player_performance={"gold_earned": 12000, "damage_to_champions": 15000, "vision_score": 30},
    )


@pytest.mark.parametrize(("queue_id", "game_mode", "map_id", "lib"), [
    (420, "CLASSIC", 11, "ranked"),
    (400, "CLASSIC", 11, "normal"),
    (450, "ARAM", 12, "aram"),
    (2400, "KIWI", 12, "aram_mayhem"),
])
def test_graph_routes_to_expected_library_and_grounds_context(tmp_path, queue_id, game_mode, map_id, lib):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "", "LLM_MODEL": "",
        "LOL_EMBEDDING_MODEL": "", "LOL_MEMORY_BACKEND": "sqlite",
    })
    match = _match(queue_id, game_mode=game_mode, map_id=map_id,
                   position=None if lib.startswith("aram") else "MIDDLE")
    service = Service(settings)
    try:
        result = service.run("u", f"s-{lib}", Review(
            question="这局该怎么复盘，最值得先改什么？", plan=["search_notes"], match=match,
        ))
    finally:
        service.close()

    search_ev = result["evidence"][0]
    assert search_ev["tool"] == "search_notes"
    assert search_ev["retrieval"]["knowledge_base"] == f"mode/{lib}"
    assert search_ev["hits"] and all(lib in h["modes"] for h in search_ev["hits"])
    allowed_ids = ({h["id"] for h in search_ev["hits"]} | {search_ev["context"]["source"]}
                   | {h["id"] for h in search_ev.get("focus_hits", [])})
    assert result["citations"] and all(c["id"] in allowed_ids for c in result["citations"])
    assert all(lib in h["modes"] for h in search_ev.get("focus_hits", []))
    assert search_ev["context"]["source"] in result["answer"] or any(
        c["id"] == search_ev["context"]["source"] for c in result["citations"]
    )


@pytest.mark.parametrize(("queue_id", "game_type", "game_mode", "map_id"), [
    (900, "MATCHED_GAME", "URF", 11),
    (1700, "MATCHED_GAME", "CHERRY", 35),
    (0, "CUSTOM_GAME", "PRACTICE_TOOL", 11),
])
def test_restricted_modes_never_borrow_strategy_citations(tmp_path, queue_id, game_type, game_mode, map_id):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "", "LLM_MODEL": "",
        "LOL_EMBEDDING_MODEL": "", "LOL_MEMORY_BACKEND": "sqlite",
    })
    match = _match(queue_id, game_mode=game_mode, map_id=map_id, position=None, game_type=game_type)
    service = Service(settings)
    try:
        result = service.run("u", "restricted", Review(
            question="打野插眼和分路对线怎么复盘？", plan=["search_notes"], match=match,
        ))
    finally:
        service.close()

    assert "不在排位、普通匹配或大乱斗专属知识库范围内" in result["answer"]
    expected_source = f"{match.match_id}@mode-review"
    assert result["citations"] and all(c["id"] == expected_source for c in result["citations"])


def test_library_checklist_enters_question_context_but_not_sources():
    match = _match(2400, game_mode="KIWI", map_id=12, position=None)
    notes = load_review_notes(Path("nonexistent-kb"))
    found = review_tools(match, notes, None).invoke("search_notes", {"query": "海克斯强化怎么复盘？"})
    context_source = found["context"]["source"]
    mode_note = found["hits"][0]["id"]

    class CaptureChat:
        def stream(self, messages):
            self.content = json.loads(messages[-1].content)
            yield AIMessageChunk(content=f"按强化边界复盘 [{context_source}] [{mode_note}]")

    chat = CaptureChat()
    answer = interpret(chat, {
        "trace": "kb-context-test",
        "request": {"question": "海克斯强化怎么复盘？", "match": match.model_dump()},
        "evidence": [{"tool": "search_notes", "status": "ok", **found}],
    }, on_token=lambda _: None)

    assert answer
    assert any("海克斯大乱斗知识库复盘框架" in text for text in chat.content["game_mode"])
    assert f"{match.match_id}@mode" not in chat.content["sources"]
    assert context_source in chat.content["sources"]
    assert mode_note in chat.content["sources"]
