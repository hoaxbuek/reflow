import json
from pathlib import Path

from langgraph.types import interrupt
from pydantic import ValidationError

from lol_agent.core.message import model_messages
from lol_agent.core.tool import ToolArgumentsError
from lol_agent.domain.review import INTERVAL_ACTIONS, UTILITY_ACTIONS, Decision, NextStep, Review, ReviewPlan
from lol_agent.domain.swings import gold_scope
from lol_agent.features.review.analysis import interpret
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.memory.player_profile import PlayerProfile
from lol_agent.observability.events import emit
from lol_agent.rag.relevance import query_terms, reference_question
from lol_agent.reliability.errors import READ_TIMEOUTS, retry_read
from lol_agent.features.review.context import advance_history, prompt_context
from lol_agent.tools.registry import infer_topic, review_tools

PROMPT = (Path(__file__).with_name("prompts") / "review.v1.md").read_text("utf-8")
PLAN_PROMPT = (Path(__file__).with_name("prompts") / "plan.v1.md").read_text("utf-8")
NEXT_PROMPT = (Path(__file__).with_name("prompts") / "next.v1.md").read_text("utf-8")
DATA_ACTIONS = INTERVAL_ACTIONS | {"get_training_progress", "unspent_gold"}


def nodes(memory, notes, chat, embeddings, settings, on_token=None, on_context=None, *,
          training_progress=None, player_profile: PlayerProfile | None = None, cancellation=None,
          goal_reader=None, goal_note_key=None):
    profile = player_profile or PlayerProfile()

    def plan(state):
        request = Review.model_validate(state["request"])
        data_tool = request.requested_data_tool if not request.plan and not request.tool_command else None
        data_plan = bool(DATA_ACTIONS.intersection(request.plan or []))
        reference = None if request.tool_command else reference_question(request.question)
        replay = bool(request.replay_refs and not (request.uses_no_match_tools or data_tool or data_plan or reference))
        steps = ["replay_timeline"] if replay else request.plan
        if steps is None and data_tool:
            steps = [data_tool]
        if steps is None and reference:
            steps = ["search_notes"]
        topic = infer_topic(request.question)
        direct = bool(steps or request.uses_utility_only or request.asks_swings or topic or "分钟" in request.question)
        if steps is None and (command := request.tool_command):
            steps = [command[0]]
        if steps is None and request.asks_swings:
            steps = ["gold_swings"]
        if steps is None and request.match and topic == "economy" and "分钟" in request.question:
            if any(phrase in request.question for phrase in (
                "经济差", "双方经济", "差多少经济", "领先多少", "落后多少", "经济是多少", "金币是多少",
            )):
                steps = ["lane_gold"]
        if steps is None and direct:
            if topic and (not request.match or request.match.player_position or "分钟" not in request.question):
                steps = ["search_notes"]
            else:
                steps = ["lane_gold"] if request.match or "分钟" in request.question else ["search_notes"]
        if steps is None and not request.follows_previous and query_terms(request.question):
            steps, direct = ["search_notes"], True
        if steps is None and chat:
            try:
                payload = {"question": request.question, "conversation": prompt_context(state)}
                selection = chat.with_structured_output(ReviewPlan, method="function_calling").invoke(
                    model_messages(PLAN_PROMPT, json.dumps(payload, ensure_ascii=False)))
                steps = selection.steps
            except Exception as exc:
                emit("planner_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
        if steps is None:
            steps = ["lane_gold"] if request.match or "分钟" in request.question else ["search_notes"]
        steps = list(dict.fromkeys(steps))
        return {"request": request.model_copy(update={"plan": steps}).model_dump() if direct else request.model_dump(),
                "direct": replay or direct and request.plan is None,
                "plan": steps, "step": 0, "evidence": [],
                "previous_goal": goal_reader() if goal_reader else memory.goal(state["user"]),
                "training_goal_saved": None, "cancelled": False}

    def approve_plan(state):
        decision = Decision.model_validate(interrupt({"kind": "review_plan", "plan": state["plan"]}))
        memory.decide(state["user"], state["trace"] + ":plan", "review_plan", decision.approve)
        plan = state["plan"] if state["request"].get("replay_refs") else decision.plan or state["plan"]
        return {"plan": list(dict.fromkeys(plan)), "cancelled": not decision.approve}

    def choose(state):
        request = Review.model_validate(state["request"])
        name = state["plan"][state["step"]]
        if name == "replay_timeline":
            return {"call": {"name": name, "args": {"question": request.question, "minute": request.minute}}}
        if name == "get_training_progress":
            return {"call": {"name": name, "args": {}}}
        if name == "unspent_gold":
            return {"call": {"name": name, "args": {}}}
        if name in INTERVAL_ACTIONS:
            interval = request.interval_ms
            if interval is None:
                return {"call": {"name": name, "error": "请给出起止时间，例如 10 到 15 分钟。"}}
            start, end = interval
            if not 0 <= start < end <= 7_200_000:
                return {"call": {"name": name, "error": "起止时间须在 0 到 120 分钟内，且起点须早于终点。"}}
            if name == "list_match_events":
                args = {"start_ms": start, "end_ms": end, "event_types": request.event_types or None}
            else:
                if start < 60_000 or start % 60_000 or end % 60_000:
                    return {"call": {"name": name, "error": "经济差需要 1 到 120 分钟内的两个整分钟快照。"}}
                args = {"start_minute": start // 60_000, "end_minute": end // 60_000}
                if gold_scope(request.question) == "team":
                    args["scope"] = "team"
            return {"call": {"name": name, "args": args}}
        if name in UTILITY_ACTIONS:
            command = request.tool_command
            content = command[1] if command and command[0] == name else request.question
            key = "expression" if name == "calculate" else "query"
            return {"call": {"name": name, "args": {key: content}}}
        if name == "lane_gold":
            interval = request.interval_ms
            if interval is not None and interval[0] >= 60_000:
                args = {"minute": min(120, interval[0] // 60_000)}
            else:
                args = {"minute": request.minute}
        else:
            args = {"query": request.question}
        if name == "search_notes":
            topic = infer_topic(request.question)
            if topic:
                args["topic"] = topic
        if name == "gold_swings":
            args = {"scope": gold_scope(request.question)}
        if chat and not state.get("direct"):
            tools = review_tools(request.match, notes, embeddings)
            payload = {"question": request.question, "minute": request.minute, "step": name,
                       "conversation": prompt_context(state), "evidence": state["evidence"],
                       "training_goal": state["previous_goal"]}
            try:
                message = chat.bind_tools([tools[name]], tool_choice=name).invoke(
                    model_messages(PROMPT, json.dumps(payload, ensure_ascii=False)))
                if len(message.tool_calls) == 1 and message.tool_calls[0]["name"] == name and not message.invalid_tool_calls:
                    candidate = message.tool_calls[0]["args"]
                    tools.validate_arguments(name, candidate)
                    if (name == "search_notes" and not query_terms(request.question)
                            and not reference_question(request.question) and candidate["query"].strip()):
                        args = {"query": candidate["query"]}
                        topic = candidate.get("topic") or infer_topic(candidate["query"])
                        if topic:
                            args["topic"] = topic
                else:
                    raise ValueError("invalid tool selection")
            except (ValidationError, ValueError) as exc:
                emit("tool_call_rejected", trace_id=state["trace"], name=name,
                     recovery="use_request_arguments", error_type=type(exc).__name__)
            except Exception as exc:
                emit("model_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
        return {"call": {"name": name, "args": args}}

    def execute(state):
        request = Review.model_validate(state["request"])
        call = state["call"]
        try:
            search_settings = settings.search if call["name"] == "search_web" else None
            if "error" in call:
                result = {"error": call["error"], "code": "invalid_interval"}
            else:
                tools = review_tools(request.match, notes, embeddings, search_settings, replay_clip=state.get("replay_clip"),
                                     training_progress=training_progress, vector_min_score=settings.rag_vector_min_score,
                                     preferred_position=profile.preferred_position)
                def invoke_tool():
                    check_cancelled(cancellation)
                    return tools.invoke(call["name"], call["args"])

                result = retry_read(invoke_tool,
                                    lambda reason: emit("tool_retry", trace_id=state["trace"],
                                                        name=call["name"], reason=reason, next_attempt=2))
            if result.get("code") in {"search_unavailable", "training_unavailable", "invalid_interval"}:
                status = "failed"
            else:
                status = "no_data" if "error" in result else "ok"
        except ReviewCancelled:
            raise
        except READ_TIMEOUTS:
            result = {"error": "工具读取超时，重试后仍未取得这项证据。", "code": "read_timeout"}
            status = "failed"
        except (ValidationError, ToolArgumentsError):
            result = {"error": "工具参数无效。"}
            status = "failed"
        except Exception as exc:
            emit("tool_error", trace_id=state["trace"], error_type=type(exc).__name__)
            result = {"error": "工具暂时不可用，本次复盘缺少这项证据。"}
            status = "failed"
        emit("tool", trace_id=state["trace"], name=call["name"], status=status, code=result.get("code"))
        return {"evidence": [*state["evidence"], {"tool": call["name"], "status": status, **result}],
                "step": state["step"] + 1}

    def reconsider(state):
        completed = [item["tool"] for item in state["evidence"]]
        available = sorted({"lane_gold", "search_notes", "gold_swings"} - set(completed))
        payload = {"question": state["request"]["question"], "evidence": state["evidence"], "available": available,
                   "conversation": prompt_context(state)}
        try:
            result = chat.with_structured_output(NextStep, method="function_calling").invoke(
                model_messages(NEXT_PROMPT, json.dumps(payload, ensure_ascii=False)))
            return {"plan": completed + ([result.action] if result.action in available else [])}
        except Exception as exc:
            emit("replan_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
            return {}

    def role_fusion_lines(item):
        context = item.get("context") or {}
        if not context.get("metrics"):
            return []
        lines = [f"本局{context['position_label']}赛后数据：{context['text']} [{context['source']}]"]
        hits = item.get("hits", [])
        if hits:
            hit = hits[0]
            lines.append(f"知识检查点：{hit['text']} [{hit['id']} · {hit['source']}]")
        focus = context.get("focus")
        focus_hits = item.get("focus_hits", [])
        focus_hit = focus_hits[0] if focus_hits else None
        if focus and focus_hit:
            if not hits or focus_hit["id"] != hits[0]["id"]:
                lines.append(f"{focus['label']}检查点：{focus_hit['text']} [{focus_hit['id']} · {focus_hit['source']}]")
            if focus["delta"] < 0:
                advice = f"训练建议：优先复盘{focus['label']}，本局为 {focus['player']}{focus['unit']}，比对位少 {abs(focus['delta'])}{focus['unit']}。"
            else:
                advice = f"训练建议：{focus['label']}当前未落后于对位，可继续检查它是否稳定转化为团队收益。"
            lines.append(advice + f"结合该检查点回看对应回合，具体原因仍需录像确认。 [{context['source']}] [{focus_hit['id']} · {focus_hit['source']}]")
        return lines

    def report(state):
        uses_replay = any(item["tool"] == "replay_timeline" for item in state["evidence"])
        uses_utility = any(item["tool"] in UTILITY_ACTIONS for item in state["evidence"])
        uses_data_tool = any(item["tool"] in DATA_ACTIONS for item in state["evidence"])
        missing_knowledge = any(item.get("code") == "knowledge_missing" for item in state["evidence"])
        question = state["request"]["question"]
        brief = profile.answer_style == "brief" and not any(word in question for word in ("详细", "展开", "具体解释"))
        interpretation = "" if uses_utility or uses_replay or uses_data_tool or missing_knowledge else interpret(
            chat, {**state, "player_profile": profile.model_dump(exclude_none=True)},
            on_token=on_token, context=settings.context, on_context=on_context, cancellation=cancellation)
        lines = [interpretation] if interpretation else []
        if not interpretation:
            for item in state["evidence"]:
                fused = role_fusion_lines(item)
                if fused:
                    lines.extend(fused)
                    continue
                if "error" in item:
                    lines.append(item["error"])
                if "text" in item:
                    lines.append(f"{item['text']} [{item['source']}]" if item.get("source") else item["text"])
                hits = item.get("hits", [])
                for hit in (hits[:1] if brief else hits):
                    lines.append(f"{hit['text']} [{hit['id']} · {hit['source']}]")
                for hit in item.get("results", []):
                    lines.append(f"{hit['title']} [{hit['id']}]\n{hit['url']}\n{hit['text']}")
                if item.get("results") and item.get("backend_errors"):
                    lines.append("部分搜索服务暂时不可用，已保留其余来源。")
            if (not uses_replay and not uses_utility and not missing_knowledge and not state["cancelled"]
                    and Review.model_validate(state["request"]).asks_cause):
                lines.append("分钟快照能核对经济差。要判断差额来自哪次击杀、回城或漏兵，需要结合当时的事件和录像。")
        if state["cancelled"]:
            lines.append("本次复盘计划已取消。")
        elif state["previous_goal"] and not missing_knowledge:
            lines.append("当前训练目标：" + state["previous_goal"])
        answer = "\n".join(lines)
        return {"answer": answer, **advance_history(state, answer)}

    def approve_goal(state):
        goal = state["request"]["training_goal"]
        decision = Decision.model_validate(interrupt({"kind": "save_goal", "goal": goal}))
        owner = goal_note_key() if goal_note_key else state["user"]
        memory.decide(owner, state["trace"] + ":goal", "save_goal", decision.approve, goal)
        return {"answer": state["answer"] + ("\n训练目标已保存。" if decision.approve else "\n已跳过保存训练目标。"),
                "training_goal_saved": decision.approve}

    return {"plan": plan, "approve_plan": approve_plan, "choose": choose, "execute": execute,
            "reconsider": reconsider, "report": report, "approve_goal": approve_goal}
