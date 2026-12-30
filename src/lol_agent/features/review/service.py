from contextlib import contextmanager
from threading import Lock
from time import monotonic
from uuid import uuid4

from langgraph.types import Command

from lol_agent.core.agent import Agent
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.domain.review import Decision, Review
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.features.review.citations import answer_citations
from lol_agent.features.review.graph import build
from lol_agent.llm.provider import providers
from lol_agent.memory.backend import MemoryBusy, build_memory
from lol_agent.observability.events import emit
from lol_agent.observability.usage import ModelUsage
from lol_agent.rag.relevance import reference_question
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.rag.vector_cache import cache_embeddings
from lol_agent.security.identity import thread_key, user_key
from lol_agent.features.review.context import comparison_key, evidence_refs
from lol_agent.features.review.tasks import summarize_task


class SessionConflict(ValueError):
    def __init__(self, message, trace_id=None):
        super().__init__(message)
        self.trace_id = trace_id


class ReviewSourceError(ClientError):
    def __init__(self, message: str, trace_id: str | None = None, status_code: int = 422):
        super().__init__(message)
        self.trace_id = trace_id
        self.status_code = status_code


_active_sessions: set[str] = set()
_active_sessions_lock = Lock()


class Service(Agent[Review | Decision, dict]):
    def __init__(self, settings: Settings):
        self.settings = settings
        self.memory = build_memory(settings)
        try:
            self.notes = load_review_notes(settings.data_dir)
            self.chat, embeddings = providers(settings)
            self.embeddings = cache_embeddings(embeddings, settings)
        except BaseException:
            self.memory.close()
            raise

    def close(self):
        self.memory.close()

    def run(self, user: str, session: str, request: Review | Decision, *,
            default_match=None, on_token=None, cancellation=None, on_progress=None, on_reset=None):
        check_cancelled(cancellation)
        started = monotonic()
        key = thread_key(user, session)
        owner = user_key(user)
        kind = "review" if isinstance(request, Review) else "resume"
        config = {"configurable": {"thread_id": key}, "recursion_limit": self.settings.recursion_limit}
        with self._claim_session(key), self.memory.session(key, self.settings.retention_days) as saver:
            spans = []
            context_packet = None

            def capture_context(report, current_state):
                nonlocal context_packet, progress_state
                context_packet = report
                progress_state = current_state
                result = {"context_packet": report}
                if note := summarize_task(current_state, [], active=True):
                    result["task_note"] = note.model_dump(exclude_none=True)
                try:
                    self.memory.traces.record_context(entry, result)
                except Exception as exc:
                    emit("trace_write_failed", trace_id=trace, entry_id=entry, error_type=type(exc).__name__)

            graph = build(self.memory, saver, self.notes, self.chat, self.embeddings, self.settings,
                          on_token=on_token, on_node=spans.append, on_context=capture_context,
                          cancellation=cancellation, on_progress=on_progress, on_reset=on_reset)
            snapshot = graph.get_state(config)
            trace = snapshot.values.get("trace") or uuid4().hex
            def record_rejection(rejected_trace, reason, details):
                entry = self.memory.traces.start(owner, key, rejected_trace, kind, details)
                self._finish_trace(entry, rejected_trace, "rejected", {"reason": reason})
                emit("request_rejected", trace_id=rejected_trace, user=owner, session=key, reason=reason)

            def conflict(reason, message):
                record_rejection(trace, reason, {})
                return SessionConflict(message, trace)
            if isinstance(request, Review):
                # Failed nodes also appear in next. Only an interrupt requires a decision.
                if snapshot.interrupts:
                    raise conflict("session_pending", "此会话有待完成的请求，请恢复或另建会话。")
                trace = uuid4().hex
                if request.match is None:
                    prior = snapshot.values.get("request", {})
                    if request.follows_previous and prior.get("match"):
                        updates = {"match": prior["match"]}
                        if not request.replay_refs and not request.uses_no_match_tools:
                            updates["replay_refs"] = prior.get("replay_refs", [])
                        if (
                            request.asks_cause
                            and "minute" not in request.model_fields_set
                            and "分钟" not in request.question
                        ):
                            updates["minute"] = prior["minute"]
                        request = Review.model_validate({**request.model_dump(), **updates})
                    elif (
                        default_match
                        and not request.replay_refs
                        and not request.reuse_match
                        and not request.uses_no_match_tools
                    ):
                        try:
                            request = request.model_copy(update={"match": default_match()})
                        except ClientError as exc:
                            if request.plan != ["search_notes"] and (
                                request.plan or not reference_question(request.question)
                            ):
                                record_rejection(trace, "match_unavailable", {"question": request.question})
                                raise ReviewSourceError(str(exc), trace, status_code=503) from exc
                replay_clip = None
                if (not request.replay_refs and not request.uses_no_match_tools and request.match and
                        request.requests_replay_context and session == f"web-{request.match.match_id}"):
                    refs = self.memory.traces.latest_replay_refs(
                        owner,
                        key,
                        self.settings.retention_days,
                        match_id=request.match.match_id,
                        server=request.match.server,
                    )
                    request = request.model_copy(update={"replay_refs": refs})
                if request.replay_refs and not request.uses_no_match_tools:
                    try:
                        request, replay_clip = self._resolve_replay(owner, key, request)
                    except ReviewSourceError as exc:
                        record_rejection(trace, "invalid_replay", {
                            "question": request.question, "replay_refs": request.replay_refs,
                        })
                        raise ReviewSourceError(str(exc), trace) from exc
                previous_note = None
                if request.follows_previous:
                    previous_note = self.memory.traces.latest_task_note(owner, key, self.settings.retention_days)
                    if (
                        previous_note
                        and request.match
                        and previous_note["task_state"].get("match_id") != request.match.match_id
                    ):
                        previous_note = None
                    prior_match = (snapshot.values.get("request") or {}).get("match")
                    if (
                        request.match
                        and prior_match
                        and comparison_key(request.match.model_dump()) != comparison_key(prior_match)
                    ):
                        previous_note = None
                data = {"request": request.model_dump(), "trace": trace, "user": owner,
                        "answer": "", "evidence": [], "previous_task_note": previous_note, "replay_clip": replay_clip}
                details = {"question": request.question, "match_id": request.match.match_id if request.match else None,
                           "minute": request.minute, "plan": request.plan, "review_plan": request.review_plan,
                           "replay_refs": request.replay_refs}
            else:
                if not snapshot.interrupts:
                    raise conflict("nothing_pending", "此会话没有等待确认的操作。")
                if request.approval_id != snapshot.interrupts[0].id:
                    raise conflict("approval_mismatch", "这项审批已过期，请核对当前待审批项。")
                emit("resume", trace_id=trace, approval_id=snapshot.interrupts[0].id)
                data = Command(resume=request.model_dump())
                details = {**request.model_dump(), "approval_id": snapshot.interrupts[0].id,
                           "approval_kind": snapshot.interrupts[0].value["kind"]}
            trace = data["trace"] if isinstance(data, dict) else snapshot.values["trace"]
            usage = ModelUsage(self.settings, trace, owner, key)
            config["callbacks"] = [usage]
            progress_state = data if isinstance(data, dict) else snapshot.values
            note = summarize_task(progress_state, [], active=True)
            entry = self.memory.traces.start(owner, key, trace, kind, details,
                                             {"task_note": note.model_dump(exclude_none=True)} if note else None)
            try:
                check_cancelled(cancellation)
                state = graph.invoke(data, config)
            except ReviewCancelled:
                result = {"nodes": spans, "elapsed_ms": round((monotonic()-started)*1000, 2),
                          "model_usage": usage.snapshot()}
                self._attach_context_and_task(result, {**progress_state, "cancelled": True}, [], context_packet)
                self._finish_trace(entry, trace, "cancelled", result)
                emit("request_cancelled", trace_id=trace, user=owner, session=key)
                raise
            except Exception as exc:
                failure = {"nodes": spans, "error_type": type(exc).__name__,
                           "elapsed_ms": round((monotonic()-started)*1000, 2), "model_usage": usage.snapshot()}
                self._attach_context_and_task(
                    failure, progress_state, [], context_packet, error_type=type(exc).__name__
                )
                self._finish_trace(entry, trace, "failed", failure)
                raise
            waiting = [{**i.value, "approval_id": i.id} for i in state.get("__interrupt__", [])]
            elapsed = round((monotonic()-started)*1000, 2)
            status = "paused" if waiting else "completed"
            if state["cancelled"]:
                status = "cancelled"
            tools = [
                {
                    "name": item["tool"],
                    "status": item["status"],
                    "code": item.get("code"),
                    "sources": list(evidence_refs(item)),
                    **({"retrieval": item["retrieval"]} if "retrieval" in item else {}),
                }
                for item in state["evidence"]
            ]
            citations = answer_citations(state)
            result = {"answer": state["answer"], "citations": citations, "pending": waiting, "plan": state["plan"],
                      "tools": tools, "nodes": spans, "elapsed_ms": elapsed, "model_usage": usage.snapshot()}
            self._attach_context_and_task(result, state, waiting, context_packet)
            self._finish_trace(entry, trace, status, result)
            emit("request", trace_id=state["trace"], user=owner, session=key,
                 steps=state["step"], elapsed_ms=elapsed,
                 failures=sum(e.get("status") == "failed" for e in state["evidence"]), paused=bool(waiting))
            response = {"trace_id": state["trace"], "answer": state["answer"], "citations": citations,
                        "evidence": state["evidence"], "steps": state["step"], "pending": waiting,
                        "elapsed_ms": elapsed, "model_usage": result["model_usage"]}
            if "task_note" in result:
                response["task_note"] = result["task_note"]
            return response

    def remember_replay(self, user: str, match, trace_id: str, clip: dict | None = None):
        key = thread_key(user, f"web-{match.match_id}")
        self.memory.traces.record_replay(user_key(user), key, trace_id,
                                        {"match": match.model_dump(), "clip": clip})

    def _resolve_replay(self, owner: str, key: str, request: Review):
        sources = []
        for ref in request.replay_refs:
            page = self.memory.traces.page(owner, key, self.settings.retention_days, limit=1, before=None, trace_id=ref)
            if not page["entries"] or page["entries"][0]["kind"] not in {"replay_file", "replay_clip"}:
                raise ReviewSourceError("回放证据未找到，请重新导入回放。")
            sources.append(page["entries"][0]["result"])
        sources.sort(key=lambda source: source.get("clip") is not None)
        trusted = sources[0]["match"]
        expected = (trusted["match_id"], trusted["server"])
        matches = [source["match"] for source in sources]
        if any((match["match_id"], match["server"]) != expected for match in matches):
            raise ReviewSourceError("当前问题的对局与回放证据不一致。")
        selected = trusted
        if request.match:
            current = request.match.model_dump()
            if (current["match_id"], current["server"]) != expected:
                raise ReviewSourceError("当前问题的对局与回放证据不一致。")
            comparison = comparison_key(current)
            compatible = next((match for match in matches if comparison_key(match) == comparison), None)
            # Replay events are match-level evidence. Gold and performance belong to the selected comparison.
            selected = {**(compatible or current), "key_events": trusted.get("key_events", [])}
        comparison = comparison_key(selected)
        clip = next((source["clip"] for source in reversed(sources) if source.get("clip")
                     and comparison_key(source["match"]) == comparison), None)
        return Review.model_validate({**request.model_dump(), "match": selected}), clip

    @staticmethod
    def _attach_context_and_task(result, state, waiting, packet, *, error_type=None):
        if packet is not None:
            result["context_packet"] = packet
        if note := summarize_task(state, waiting, error_type=error_type):
            result["task_note"] = note.model_dump(exclude_none=True)

    def _finish_trace(self, entry: int, trace: str, status: str, result: dict):
        try:
            self.memory.traces.finish(entry, status, result)
        except Exception as exc:
            emit("trace_write_failed", trace_id=trace, entry_id=entry, error_type=type(exc).__name__)

    def session_trace(self, user: str, session: str, *, limit: int = 20, before: int | None = None,
                      trace_id: str | None = None):
        if not 1 <= limit <= 50 or (before is not None and not 1 <= before <= 2**63 - 1):
            raise ValueError("分页参数无效")
        return self.memory.traces.page(user_key(user), thread_key(user, session), self.settings.retention_days,
                                       limit=limit, before=before, trace_id=trace_id)

    @contextmanager
    def _claim_session(self, key: str):
        with _active_sessions_lock:
            if key in _active_sessions:
                raise SessionConflict("此会话正在处理另一项请求，请稍后重试。")
            _active_sessions.add(key)
        try:
            yield
        except MemoryBusy as exc:
            raise SessionConflict(str(exc)) from exc
        finally:
            with _active_sessions_lock:
                _active_sessions.remove(key)

    def forget_session(self, user: str, session: str):
        key = thread_key(user, session)
        with self._claim_session(key):
            self.memory.forget_session(key)
