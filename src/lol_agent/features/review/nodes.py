import json
import re
from pathlib import Path

from langgraph.types import interrupt
from pydantic import ValidationError

from lol_agent.core.message import model_messages
from lol_agent.core.tool import ToolArgumentsError
from lol_agent.domain.review import (INTERVAL_ACTIONS, UTILITY_ACTIONS, Decision, Match, NextStep, Review,
                                     ReviewPlan)
from lol_agent.domain.swings import gold_scope
from lol_agent.features.review.analysis import interpret, should_skip_role_context
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.observability.events import emit
from lol_agent.rag.hex101 import is_hex_query
from lol_agent.rag.relevance import query_terms, reference_question
from lol_agent.rag.retrieval import SEARCH_COLLECTIONS
from lol_agent.rag.tree import build_kb_tree
from lol_agent.reliability.errors import READ_TIMEOUTS, retry_read
from lol_agent.features.review.context import advance_history, prompt_context
from lol_agent.tools.registry import infer_topic, review_tools
from lol_agent.tools.registry import resolve_retrieval_scope

PROMPT = (Path(__file__).with_name("prompts") / "review.v1.md").read_text("utf-8")
PLAN_PROMPT = (Path(__file__).with_name("prompts") / "plan.v1.md").read_text("utf-8")
NEXT_PROMPT = (Path(__file__).with_name("prompts") / "next.v1.md").read_text("utf-8")
DATA_ACTIONS = INTERVAL_ACTIONS | {"unspent_gold"}


def nodes(memory, notes, chat, embeddings, settings, on_token=None, on_context=None, *, cancellation=None,
          on_progress=None, on_reset=None):

    def plan(state):
        request = Review.model_validate(state["request"])
        data_tool = request.requested_data_tool if not request.plan and not request.tool_command else None
        data_plan = bool(DATA_ACTIONS.intersection(request.plan or []))
        reference = None if request.tool_command else reference_question(request.question)
        hypo = request.asks_hypothetical_matchup and request.plan is None and not request.tool_command
        situation = request.requests_situation and request.plan is None and not request.tool_command
        hex_mode_flag = bool(request.match and (
            request.match.queue_id == 2400 or request.match.game_mode == "KIWI"
        ))
        has_non_hex_match = bool(request.match and not hex_mode_flag)
        hex_fast = (is_hex_query(request.question, is_hex_mode=hex_mode_flag, has_non_hex_match=has_non_hex_match)
                    and request.plan is None and not request.tool_command)
        # 追问“那20分钟呢？”且上一轮用的是局势账本时继承局势工具，避免退成纯 lane_gold 经济模板。
        # 注意 service.run 新请求会把 state["evidence"] 预置为 []，因此主要从历史最后一轮记录的 tools/facts 判断。
        prior_tools = {e.get("tool") for e in (state.get("evidence") or []) if isinstance(e, dict)}
        last_turn = (state.get("history") or [{}])[-1]
        prior_tools.update(t for t in (last_turn.get("tools") or []) if isinstance(t, str))
        for fact in (last_turn.get("facts") or []):
            src = str((fact or {}).get("source") or "")
            if any(tag in src for tag in ("@situation-", "@method-frame-", "@objectives-")):
                prior_tools.add("situation_at_minute")
        if (not situation and not hypo and request.plan is None and not request.tool_command
                and request.follows_previous and request.has_time_anchor
                and "situation_at_minute" in prior_tools and request.requested_data_tool is None
                and not any(w in request.question for w in ("经济", "金币", "胜率"))):
            situation = True
        replay = bool(request.replay_refs and request.requests_replay_context
                      and not situation and not hypo and not hex_fast and not (
                          request.uses_no_match_tools or data_tool or data_plan or reference))
        steps = ["replay_timeline"] if replay else request.plan
        if steps is None and hex_fast:
            steps = ["search_notes"]
        if steps is None and hypo:
            steps = ["search_notes"]
        if steps is None and situation:
            steps = ["situation_at_minute"] if request.situation_fact_only else ["situation_at_minute", "search_notes"]
        if steps is None and data_tool:
            steps = [data_tool]
        if steps is None and reference:
            steps = ["search_notes"]
        topic = infer_topic(request.question)
        # 只有明确数字分钟或 MM:SS 才走分钟快照快路径；“前几分钟/几分钟刷新”等虚指不能拿默认 15 分钟回答。
        has_min = request.has_time_anchor
        direct = bool(steps or request.uses_utility_only or request.asks_swings or topic or has_min)
        if steps is None and (command := request.tool_command):
            steps = [command[0]]
        if steps is None and request.asks_swings:
            steps = ["gold_swings"]
        if steps is None and request.match and topic == "economy" and has_min:
            if any(phrase in request.question for phrase in (
                "经济差", "双方经济", "差多少经济", "领先多少", "落后多少", "经济是多少", "金币是多少",
            )):
                steps = ["lane_gold"]
        if steps is None and direct:
            if topic and (not request.match or request.match.player_position or not has_min):
                steps = ["search_notes"]
            else:
                steps = ["lane_gold"] if request.match or has_min else ["search_notes"]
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
            steps = ["lane_gold"] if request.match or has_min else ["search_notes"]
        steps = list(dict.fromkeys(steps))
        # 快路径只写运行时 state["plan"]，不把自动生成的 steps 锁死进 request["plan"]：
        # 用户显式传入的 plan 才代表不可被补查改写的计划。
        return {"request": request.model_dump(),
                "direct": replay or direct and request.plan is None,
                "plan": steps, "step": 0, "evidence": [], "cancelled": False}

    def approve_plan(state):
        decision = Decision.model_validate(interrupt({"kind": "review_plan", "plan": state["plan"]}))
        memory.decide(state["user"], state["trace"] + ":plan", "review_plan", decision.approve)
        plan = state["plan"] if state["request"].get("replay_refs") else decision.plan or state["plan"]
        return {"plan": list(dict.fromkeys(plan)), "cancelled": not decision.approve}

    def choose(state):
        request = Review.model_validate(state["request"])
        name = state["plan"][state["step"]]
        collection_choice = None
        # 知识库树重路由：reconsider 指定了子库与新查询时直接按路由执行，不再重复问模型。
        route = state.get("route")
        if name == "search_notes" and route:
            emit("kb_route", trace_id=state["trace"], stage="reroute", **route)
            return {"call": {"name": name, "args": {"query": route["query"], "collection": route["collection"]}},
                    "route": None}
        if name == "replay_timeline":
            return {"call": {"name": name, "args": {"question": request.question, "minute": request.minute}}}
        if name == "situation_at_minute":
            return {"call": {"name": name, "args": {"question": request.question, "minute": request.minute}}}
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
            is_macro_step = "situation_at_minute" in (state.get("plan") or []) or any(
                e.get("tool") == "situation_at_minute" for e in state.get("evidence", [])
            )
            if is_macro_step:
                cleaned_q = re.sub(r"\d{1,3}\s*分钟|\d{1,3}:[0-5]\d", " ", request.question)
                args["query"] = (" ".join(cleaned_q.split()) or request.question)[:2000]
                args["collection"] = "macro"
        if name == "gold_swings":
            args = {"scope": gold_scope(request.question)}
        if chat and not state.get("direct"):
            tools = review_tools(request.match, notes, embeddings, replay_clip=state.get("replay_clip"))
            payload = {"question": request.question, "minute": request.minute, "step": name,
                       "conversation": prompt_context(state), "evidence": state["evidence"]}
            if name == "search_notes":
                scope = resolve_retrieval_scope(request.match, request.question)
                champion_ids = ((request.match.player_champion_id, request.match.opponent_champion_id)
                                if request.match else None)
                payload["kb_tree"] = build_kb_tree(notes, scope["named_lib"], scope["position"],
                                                   champion_ids=champion_ids,
                                                   patch=request.match.patch if request.match else "general")
            try:
                message = chat.bind_tools([tools[name]], tool_choice=name).invoke(
                    model_messages(PROMPT, json.dumps(payload, ensure_ascii=False)))
                if (
                    len(message.tool_calls) == 1
                    and message.tool_calls[0]["name"] == name
                    and not message.invalid_tool_calls
                ):
                    candidate = message.tool_calls[0]["args"]
                    tools.validate_arguments(name, candidate)
                    collection_choice = candidate.get("collection")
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
        if name == "search_notes" and collection_choice in SEARCH_COLLECTIONS:
            # 模型选择的检索角度只在当前模式库内过滤；非法值已由 schema 校验兜底回 all。
            args["collection"] = collection_choice
        return {"call": {"name": name, "args": args}}

    def execute(state):
        if on_progress is not None:
            on_progress("retrieving")
        request = Review.model_validate(state["request"])
        call = state["call"]
        try:
            search_settings = settings.search if call["name"] == "search_web" else None
            if "error" in call:
                result = {"error": call["error"], "code": "invalid_interval"}
            else:
                tools = review_tools(
                    request.match,
                    notes,
                    embeddings,
                    search_settings,
                    replay_clip=state.get("replay_clip"),
                    vector_min_score=settings.rag_vector_min_score,
                )
                def invoke_tool():
                    check_cancelled(cancellation)
                    return tools.invoke(call["name"], call["args"])

                result = retry_read(invoke_tool,
                                    lambda reason: emit("tool_retry", trace_id=state["trace"],
                                                        name=call["name"], reason=reason, next_attempt=2))
            if result.get("code") in {"search_unavailable", "invalid_interval"}:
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
        question = state["request"]["question"]
        raw_match = state["request"].get("match")
        match_obj = Match.model_validate(raw_match) if raw_match else None
        scope = resolve_retrieval_scope(match_obj, question)
        champion_ids = ((match_obj.player_champion_id, match_obj.opponent_champion_id)
                        if match_obj else None)
        kb_tree = build_kb_tree(notes, scope["named_lib"], scope["position"],
                                champion_ids=champion_ids,
                                patch=match_obj.patch if match_obj else "general")
        payload = {"question": question, "evidence": state["evidence"], "available": available,
                   "kb_tree": kb_tree, "conversation": prompt_context(state)}
        try:
            result = chat.with_structured_output(NextStep, method="function_calling").invoke(
                model_messages(NEXT_PROMPT, json.dumps(payload, ensure_ascii=False)))
            if result.action == "search_notes" and result.collection and (result.query or "").strip():
                route = {"collection": result.collection, "query": result.query.strip()}
                emit("kb_route", trace_id=state["trace"], stage="replan", **route)
                return {"plan": completed + ["search_notes"], "route": route}
            return {"plan": completed + ([result.action] if result.action in available else [])}
        except Exception as exc:
            emit("replan_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
            return {}

    def role_fusion_lines(item):
        context = item.get("context") or {}
        if context.get("kind") == "mode" and context.get("source") and context.get("text"):
            lines = [f"{context['label']}：{context['text']} [{context['source']}]"]
            for hit in item.get("hits", [])[:2]:
                lines.append(f"知识检查点：{hit['text']} [{hit['id']} · {hit['source']}]")
            return lines
        if not context.get("metrics"):
            return []
        lines = [f"本局{context['position_label']}赛后数据：{context['text']} [{context['source']}]"]
        hits = item.get("hits", [])
        # 前两条知识检查点都进入兜底答案，避免单条新笔记把 gold 笔记挤出输出。
        for hit in hits[:2]:
            lines.append(f"知识检查点：{hit['text']} [{hit['id']} · {hit['source']}]")
        focus = context.get("focus")
        focus_hits = item.get("focus_hits", [])
        focus_hit = focus_hits[0] if focus_hits else None
        if focus and focus_hit:
            if not hits or focus_hit["id"] != hits[0]["id"]:
                lines.append(f"{focus['label']}检查点：{focus_hit['text']} [{focus_hit['id']} · {focus_hit['source']}]")
            if focus["delta"] < 0:
                advice = (
                    f"训练建议：优先复盘{focus['label']}，本局为 {focus['player']}{focus['unit']}，比对位少 "
                    f"{abs(focus['delta'])}{focus['unit']}。"
                )
            else:
                advice = f"训练建议：{focus['label']}当前未落后于对位，可继续检查它是否稳定转化为团队收益。"
            lines.append(
                advice
                + (
                    f"结合该检查点回看对应回合，具体原因仍需录像确认。 [{context['source']}] [{focus_hit['id']} · "
                    f"{focus_hit['source']}]"
                )
            )
        return lines

    def report(state):
        uses_replay = any(item["tool"] == "replay_timeline" for item in state["evidence"])
        uses_swings = any(item["tool"] == "gold_swings" for item in state["evidence"])
        uses_utility = any(item["tool"] in UTILITY_ACTIONS for item in state["evidence"])
        uses_data_tool = any(item["tool"] in DATA_ACTIONS for item in state["evidence"])
        missing_knowledge = any(item.get("code") == "knowledge_missing" for item in state["evidence"])
        question = state["request"]["question"]
        brief = any(word in question for word in ("简短", "简要")) and not any(
            word in question for word in ("详细", "展开", "具体解释"))
        interpretation = "" if uses_utility or uses_replay or uses_data_tool or uses_swings else interpret(
            chat, state, on_token=on_token, context=settings.context, on_context=on_context,
            cancellation=cancellation, on_progress=on_progress, on_reset=on_reset)
        lines = [interpretation] if interpretation else []
        if not interpretation:
            has_ok_evidence = any(item.get("status") == "ok" and "error" not in item for item in state["evidence"])
            if (chat and not uses_replay and not uses_swings and not uses_utility and not uses_data_tool
                    and not missing_knowledge and not state["cancelled"] and has_ok_evidence):
                lines.append("模型本轮未产出可验证的分析结论；以下仅为原始证据摘录，不是模型回答。")
            has_situation = any(e.get("tool") == "situation_at_minute" for e in state["evidence"])
            for item in state["evidence"]:
                if has_situation and item.get("tool") == "search_notes":
                    for hit in item.get("hits", [])[:2]:
                        lines.append(f"方法框架：{hit['text']} [{hit['id']} · {hit['source']}]")
                    continue
                view_item = ({k: v for k, v in item.items() if k != "context"}
                             if should_skip_role_context(question, item) else item)
                fused = role_fusion_lines(view_item)
                if fused:
                    lines.extend(fused)
                    continue
                if "error" in item:
                    lines.append(item["error"])
                if "text" in item:
                    lines.append(f"{item['text']} [{item['source']}]" if item.get("source") else item["text"])
                for sec_id, sec_text in (item.get("situation_sections") or {}).items():
                    if sec_id != item.get("source"):
                        lines.append(f"{sec_text} [{sec_id}]")
                hits = item.get("hits", [])
                for hit in (hits[:1] if brief else hits):
                    lines.append(f"{hit['text']} [{hit['id']} · {hit['source']}]")
                if item.get("matchup_focus"):
                    for hit in item.get("matchup_hits", []):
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
        answer = "\n".join(lines)
        if missing_knowledge and any((item.get("context") or {}).get("text") for item in state["evidence"]):
            answer = "未检索到匹配的外部攻略资料，以下仅基于本局可核对数据与口径边界作答。\n" + answer
        return {"answer": answer, **advance_history(state, answer)}

    return {"plan": plan, "approve_plan": approve_plan, "choose": choose, "execute": execute,
            "reconsider": reconsider, "report": report}
