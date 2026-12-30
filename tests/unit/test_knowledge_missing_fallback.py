from pathlib import Path

from langchain_core.runnables import RunnableLambda

from lol_agent.core.config import Settings
from lol_agent.domain.review import Match, PlayerPerformance, Review
from lol_agent.features.review.service import Service
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.tools.registry import review_tools


def _rich_match():
    return Match(
        match_id="KM-15", server="HN1", patch="26.24", queue_id=420,
        player_id=1, comparison_id=6, player_position="TOP", player_champion_id=122, opponent_champion_id=86,
        frames=[{"minute": 15, "player_gold": 8000, "opponent_gold": 7000, "current_gold": 600}],
        player_performance=PlayerPerformance(gold_earned=8000, damage_to_champions=12000),
        opponent_performance=PlayerPerformance(gold_earned=7000, damage_to_champions=15000),
    )


def test_game_question_without_wiki_keeps_match_context_offline(tmp_path):
    svc = Service(Settings(tmp_path))  # chat=None 离线兜底
    r = svc.run("u", "s", Review(question="这局版本破败王者之刃改了什么？", match=_rich_match()))
    assert r["answer"] != "没有匹配到能回答这个问题的资料。"
    assert "未检索到匹配的外部攻略资料" in r["answer"]
    ev = next(e for e in r["evidence"] if e["tool"] == "search_notes")
    assert ev["code"] == "knowledge_missing" and "context" in ev
    assert "15000" in r["answer"]  # 本局确定性指标进入输出
    svc.close()


def test_game_question_with_model_interprets_context_and_declares_gap(tmp_path):
    class FakeChat:
        def with_structured_output(self, schema, **kw):
            return RunnableLambda(lambda _: schema.model_validate({
                "text": "本局英雄伤害为 12000 点伤害，对手为 15000 点伤害。 [KM-15@role-performance]",
                "citations": ["KM-15@role-performance"],
            }))

    svc = Service(Settings(tmp_path))
    svc.chat = FakeChat()
    r = svc.run("u", "s", Review(question="鳄鱼打剑姬一级怎么换血？", match=_rich_match()))
    assert "未检索到匹配的外部攻略资料" in r["answer"]
    assert "12000" in r["answer"]
    svc.close()


def test_empty_collection_falls_back_and_records_metadata():
    notes = load_review_notes(Path("nonexistent"))
    m_aram = Match(match_id="ARAM-C", server="HN1", patch="26.24", queue_id=450, game_mode="ARAM", map_id=12,
                   frames=[{"minute": 10, "player_gold": 5000}])
    tools = review_tools(m_aram, notes, None)
    res = tools.invoke("search_notes", {"query": "这局大乱斗怎么复盘", "collection": "baselines"})
    assert res["retrieval"]["collection"] is None
    assert res["retrieval"]["collection_fallback"]["from"] == "baselines"
    for hit in res.get("hits") or []:
        assert "aram" in (hit.get("modes") or [])


def test_knowledge_missing_does_not_short_circuit_remaining_plan(tmp_path):
    svc = Service(Settings(tmp_path))  # 离线 chat=None
    # 显式两步计划：第一步未命中也不应截断第二步 lane_gold
    r = svc.run("u", "s", Review(question="15 分钟肉装出装思路", match=_rich_match(),
                                 plan=["search_notes", "lane_gold"]))
    tools_run = [e["tool"] for e in r["evidence"]]
    assert tools_run == ["search_notes", "lane_gold"]
    assert r["steps"] == 2
    svc.close()
