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
          training_progress=None, player_profile=None, cancellation=None,
          goal_reader=None, goal_note_key=None):
    graph = StateGraph(ReviewState)
    for name, fn in nodes(memory, notes, chat, embeddings, settings, on_token=on_token, on_context=on_context,
                          training_progress=training_progress, player_profile=player_profile,
                          cancellation=cancellation, goal_reader=goal_reader,
                          goal_note_key=goal_note_key).items():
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
        if evidence.get("code") == "knowledge_missing" and not request["plan"] and not request["review_plan"]:
            return "report"
        if chat and not request["plan"] and not request["review_plan"] and state["step"] < min(2, settings.max_rounds):
            return "reconsider"
        return next_step(state)

    graph.add_conditional_edges("execute", after_tool)
    graph.add_conditional_edges("reconsider", next_step)
    graph.add_conditional_edges("report", lambda s: "approve_goal" if s["request"]["training_goal"] and not s["cancelled"] else END)
    graph.add_edge("approve_goal", END)
    return graph.compile(checkpointer=saver)
