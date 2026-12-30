import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.domain.review import Match, PlayerPerformance, Review
from lol_agent.features.review.service import Service
from lol_agent.rag.retrieval import Note, search
from lol_agent.tools.registry import review_tools


@pytest.mark.parametrize(("question", "position"), [
    ("鳄鱼打剑姬一级怎么换血？", "TOP"),
    ("这局版本破败王者之刃改了什么？", "BOTTOM"),
    ("小龙几分钟刷新？", "JUNGLE"),
    ("苹果派用多少度烤？", "MIDDLE"),
    ("英雄联盟可以在苹果手机上玩吗？", "MIDDLE"),
])
def test_web_reports_no_knowledge_with_stats_and_model_configured(tmp_path, question, position):
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"rag-no-answer-user":"rag-no-answer-test"}',
    })
    match = Match(match_id="rag-no-answer", server="HN1", patch="26.23", frames=[],
                  player_position=position, player_performance=PlayerPerformance(gold_earned=10_000))
    with TestClient(create_app(settings)) as client:
        service = client.app.state.service
        service.chat = Mock()
        service.embeddings = Mock()
        service.embeddings.embed_query.return_value = [1.0, 0.0]
        service.embeddings.embed_documents.side_effect = lambda docs: [[0.0, 1.0] for _ in docs]
        reply = client.post("/sessions/web-rag-no-answer/review/stream",
                            headers={"Authorization": "Bearer rag-no-answer-test"},
                            json={"question": question, "match": match.model_dump()})
        events = [json.loads(line[6:]) for line in reply.text.splitlines() if line.startswith("data: ")]
        answer = next(event["result"] for event in events if event["type"] == "done")
        evidence = answer["evidence"][0]
        if "苹果" in question:
            # 非游戏领域问题：保持严格拒答，不拿本局经济数据作答、不调用模型。
            assert answer["answer"] == "没有匹配到能回答这个问题的资料。"
            assert evidence["status"] == "no_data" and evidence["code"] == "knowledge_missing"
            assert evidence["hits"] == []
            assert "context" not in evidence and "focus_hits" not in evidence
            assert service.chat.mock_calls == []
            service.embeddings.embed_query.assert_called_once_with(question)
        else:
            # 游戏内未收录主题：保留本局确定性 context，输出明确声明与本局事实，不只回一句拒答。
            assert evidence["code"] == "knowledge_missing"
            assert evidence["hits"] == []
            assert "context" in evidence
            assert "未检索到匹配的外部攻略资料" in answer["answer"]
            assert answer["answer"] != "没有匹配到能回答这个问题的资料。"


def test_supported_patch_outranks_unrelated_or_other_patch_notes():
    notes = [
        Note(id="old", patch="26.22", title="小龙刷新", source="mock", text="小龙在 06:00 首次刷新。"),
        Note(id="generic", patch="general", title="小龙刷新", source="mock", text="小龙在 07:00 首次刷新。"),
        Note(id="other-objective", patch="26.23", title="小龙与野怪", source="mock",
             text="小龙属于史诗野怪。红色野怪在 05:00 刷新。"),
        Note(id="current", patch="26.23", title="小龙刷新时间", source="mock", text="小龙在 05:30 首次刷新。"),
    ]
    query = "小龙几分钟刷新？"
    assert [note.id for note in search(notes, query, "26.23", None, position="JUNGLE")] == ["current"]
    assert [note.id for note in search(notes, "26.22 版本" + query, "26.23", None)] == ["old"]
    assert search(notes, query, "26.24", None) == []


def test_match_position_filters_without_endgame_stats(tmp_path):
    service = Service(Settings(tmp_path))
    match = Match(match_id="role-without-stats", server="HN1", patch="26.23", frames=[], player_position="TOP")
    question = "上单想回城，怎么把兵线推进塔？"
    other_role = Note(id="role/mid/filter-probe", patch="general", title="中路回城推线", source="过滤测试",
                      text="回城前尽量把兵线完整送进塔。", keywords=[question])
    notes = [*service.notes, other_role]
    # 无对局但问题明确提到上单：问题措辞推断位置，中路探针同样被过滤。
    unfiltered = review_tools(None, notes, None).invoke("search_notes", {"query": question})
    assert unfiltered["retrieval"]["position_source"] == "question"
    assert all(note["id"] != other_role.id for note in unfiltered["hits"])

    # 与本局无关的中性查询不携带位置信号：位置专属笔记对池可见（用按 id 直查排除排名干扰）。
    neutral = review_tools(None, notes, None).invoke("search_notes", {"query": "回城前怎么处理兵线"})
    assert neutral["retrieval"].get("position") is None
    probe_pool = search(notes, "role/mid/filter-probe", "26.23", None)
    assert [n.id for n in probe_pool] == ["role/mid/filter-probe"]
    assert search(notes, "role/mid/filter-probe", "26.23", None, position="TOP") == []

    result = review_tools(match, notes, None).invoke("search_notes", {"query": question})
    assert result["hits"]
    assert all(note["id"].startswith(("role/top/", "review/", "ref/")) for note in result["hits"])


def test_standalone_reference_lookup_can_report_no_knowledge_without_client(tmp_path):
    def offline_client():
        raise ClientError("客户端未启动")

    result = Service(Settings(tmp_path)).run("a", "rag-only", Review(question="鳄鱼打剑姬一级怎么换血？"),
                                             default_match=offline_client)
    assert result["evidence"][0]["code"] == "knowledge_missing"
