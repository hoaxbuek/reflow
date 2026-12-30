import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from lol_agent.core.config import Settings
from lol_agent.domain.review import Match, Review
from lol_agent.features.review.nodes import nodes
from lol_agent.features.review.service import Service


class OrchestrationSpy:
    """区分规划、选参绑定、补查重路由三类模型调用，避免统计混淆。"""

    def __init__(self, next_step_plan=None):
        self.counts = {"ReviewPlan": 0, "NextStep": 0, "Interpretation": 0}
        self.bind_tools_calls = 0
        self.next_step_plan = next_step_plan or {
            "action": "search_notes", "collection": "methods", "query": "兵线 回城 复盘方法",
        }

    def bind_tools(self, tools, tool_choice):
        self.bind_tools_calls += 1
        return RunnableLambda(lambda _: AIMessage(content="", tool_calls=[
            {"id": "t1", "name": tool_choice, "args": {"query": "复盘方法"}},
        ]))

    def with_structured_output(self, schema, **kwargs):
        name = schema.__name__
        def build(_):
            self.counts[name] = self.counts.get(name, 0) + 1
            if name == "ReviewPlan":
                return schema.model_validate({"steps": ["search_notes"]})
            if name == "NextStep":
                return schema.model_validate(self.next_step_plan)
            return schema.model_validate({"text": "仅依据本局可核对数据。", "citations": ["src"]})
        return RunnableLambda(build)


def _match():
    from lol_agent.domain.review import PlayerPerformance
    return Match(match_id="ORCH-1", server="HN1", patch="26.24", queue_id=420,
                 player_position="TOP", frames=[{"minute": 10, "player_gold": 5000, "opponent_gold": 5100}],
                 player_performance=PlayerPerformance(gold_earned=5000, damage_to_champions=8000))


@pytest.mark.parametrize("question", ["这局上单怎么提升？", "帮我分析一下对线补刀"])
def test_plan_fast_path_does_not_lock_request_plan_and_skips_unneeded_replan(tmp_path, question):
    svc = Service(Settings(tmp_path))
    spy = OrchestrationSpy()
    svc.chat = spy

    # 直接验证 plan 节点输出：快路径写入 state["plan"]，但不覆写 request["plan"]
    node_fns = nodes(svc.memory, svc.notes, spy, None, svc.settings)
    out = node_fns["plan"]({"request": Review(question=question, match=_match()).model_dump(), "trace": "t"})
    assert out["plan"] and out["direct"] is True
    assert out["request"]["plan"] is None
    assert spy.counts["ReviewPlan"] == 0

    # 端到端：证据充足时快路径省 ReviewPlan 调用，也不触发无意义 reconsider 补查。
    r = svc.run("u", "s", Review(question=question, match=_match()))
    assert r["steps"] == 1
    assert spy.counts["ReviewPlan"] == 0
    assert spy.counts["NextStep"] == 0
    svc.close()


@pytest.mark.parametrize("question", ["这局上单怎么提升？", "帮我分析一下对线补刀"])
def test_natural_questions_reach_reconsider_and_choose_route_without_loops(tmp_path, question):
    svc = Service(Settings(tmp_path))
    svc.notes = []  # 强制知识检索无命中（证据不足）
    spy = OrchestrationSpy(next_step_plan={
        "action": "search_notes", "collection": "methods", "query": "回城 兵线 处理",
    })
    svc.chat = spy
    r = svc.run("u", "s", Review(question=question, match=_match()))

    # 自然提问证据不足时进一次 reconsider；choose 消费 route 执行第二次检索，不超步数不死循环。
    assert spy.counts["NextStep"] == 1
    search_calls = [e for e in r["evidence"] if e["tool"] == "search_notes"]
    assert len(search_calls) == 2
    assert search_calls[1]["retrieval"]["query"] == "回城 兵线 处理"
    assert r["steps"] <= 2
    svc.close()


@pytest.mark.parametrize("max_rounds", [1, 2])
def test_reconsider_never_exceeds_max_rounds(tmp_path, max_rounds):
    svc = Service(Settings(tmp_path, max_rounds=max_rounds))
    svc.notes = []
    spy = OrchestrationSpy(next_step_plan={
        "action": "search_notes", "collection": "methods", "query": "兵线 复盘",
    })
    svc.chat = spy
    r = svc.run("u", "s", Review(question="这局上单怎么提升？", match=_match()))

    assert r["steps"] <= max_rounds
    if max_rounds == 1:
        assert spy.counts["NextStep"] == 0  # 已达 max_rounds=1，不再补查
    svc.close()


def test_explicit_plan_is_not_rewritten_by_reconsider(tmp_path):
    svc = Service(Settings(tmp_path))
    spy = OrchestrationSpy()
    svc.chat = spy
    r = svc.run("u", "s", Review(question="这局上单怎么提升？", match=_match(),
                                 plan=["search_notes", "lane_gold"]))
    assert r["steps"] == 2
    assert spy.counts["NextStep"] == 0  # 显式计划不被补查改写
    svc.close()
