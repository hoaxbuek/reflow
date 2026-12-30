from time import monotonic

from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph

from lol_agent.domain.review import UTILITY_ACTIONS
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.features.review.nodes import nodes
from lol_agent.observability.events import emit
from lol_agent.features.review.state import ReviewState


def traced(name, fn, on_node, cancellation=None):
    def run(state):
        started = monotonic()
        status = "failed"
        try:
            try:
                check_cancelled(cancellation)
                result = fn(state)
            except GraphInterrupt:
                check_cancelled(cancellation)
                status = "paused"
                raise
            check_cancelled(cancellation)
            status = "completed"
            return result
        except ReviewCancelled:
            status = "cancelled"
            raise
        finally:
            span = {"node": name, "status": status, "elapsed_ms": round((monotonic()-started)*1000, 2)}
            emit("node", trace_id=state["trace"], **span)
            if on_node is not None:
                on_node(span)
    return run


def build(memory, saver, notes, chat, embeddings, settings, on_token=None, on_node=None, on_context=None, *,
          cancellation=None, on_progress=None, on_reset=None):
    graph = StateGraph(ReviewState)
    for name, fn in nodes(memory, notes, chat, embeddings, settings, on_token=on_token, on_context=on_context,
                          cancellation=cancellation, on_progress=on_progress, on_reset=on_reset).items():
        graph.add_node(name, traced(name, fn, on_node, cancellation))
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", lambda s: "approve_plan" if s["request"]["review_plan"] else "choose")
    graph.add_conditional_edges("approve_plan", lambda s: "report" if s["cancelled"] else "choose")
    graph.add_edge("choose", "execute")
    def next_step(state):
        return "choose" if state["step"] < min(len(state["plan"]), settings.max_rounds) else "report"

    def after_tool(state):
        request = state["request"]
        evidence = state["evidence"][-1]
        if evidence["tool"] in UTILITY_ACTIONS:
            return next_step(state)
        # 只有用户显式传入的 plan / review_plan 才锁定步骤，不允许补查改写。
        if chat and not request.get("plan") and not request.get("review_plan"):
            limit = min(2, settings.max_rounds)
            if not state.get("direct") and state["step"] < limit:
                return "reconsider"
            # 快路径（direct）保留省调用优势：仅当首步证据不足且已有本局 context 依托时补查一次，
            # 纯空拒答（无 context 无 hits）不消耗额外模型补查规划调用。
            has_context = any((e.get("context") or {}).get("text") for e in state["evidence"])
            insufficient = evidence.get("status") != "ok" or "error" in evidence
            if state.get("direct") and insufficient and has_context and state["step"] < limit:
                return "reconsider"
        return next_step(state)

    graph.add_conditional_edges("execute", after_tool)
    graph.add_conditional_edges("reconsider", next_step)
    graph.add_edge("report", END)
    return graph.compile(checkpointer=saver)
