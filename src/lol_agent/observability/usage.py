from threading import Lock
from time import perf_counter

from langchain_core.callbacks import BaseCallbackHandler

from lol_agent.observability.events import emit


class ModelUsage(BaseCallbackHandler):
    def __init__(self, settings, trace, user, session):
        self.settings = settings
        self.fields = {"trace_id": trace, "user": user, "session": session, "model": settings.model}
        self._lock = Lock()
        self._running = {}
        self._calls = []

    def on_llm_start(self, serialized, prompts, *, run_id, metadata=None, **kwargs):
        meta = metadata or {}
        with self._lock:
            self._running[run_id] = (perf_counter(), meta.get("langgraph_node", "model"),
                                     meta.get("ls_model_name") or self.settings.model)

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self.on_llm_start(serialized, messages, **kwargs)

    def on_llm_end(self, response, *, run_id, **kwargs):
        usages = []
        for group in response.generations:
            for generation in group:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
                if usage:
                    usages.append((usage.get("input_tokens"), usage.get("output_tokens")))
        # Some providers expose request-level totals without message metadata.
        if not usages:
            usage = (response.llm_output or {}).get("token_usage") or {}
            usages.append((usage.get("prompt_tokens"), usage.get("completion_tokens")))
        known = [pair for pair in usages if all(type(n) is int and n >= 0 for n in pair)]
        self._record(run_id, "completed", known)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._record(run_id, "failed", [])

    def _record(self, run_id, status, usage):
        with self._lock:
            started, stage, model = self._running.pop(run_id, (perf_counter(), "model", self.settings.model))
            input_tokens = sum(pair[0] for pair in usage) if usage else None
            output_tokens = sum(pair[1] for pair in usage) if usage else None
            priced = usage and (self.settings.input_price or self.settings.output_price)
            cost = ((input_tokens * self.settings.input_price + output_tokens * self.settings.output_price)
                    / 1_000_000 if priced else None)
            call = {
                "stage": stage,
                "model": model,
                "status": status,
                "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "estimated_cost": cost,
            }
            self._calls.append(call)
        emit("usage", **(self.fields | call))

    def snapshot(self):
        with self._lock:
            calls = list(self._calls)
        measured = [call for call in calls if call["input_tokens"] is not None]
        priced = [call["estimated_cost"] for call in measured if call["estimated_cost"] is not None]
        return {
            "calls": len(calls), "failed_calls": sum(call["status"] == "failed" for call in calls),
            "calls_with_usage": len(measured),
            "input_tokens": sum(call["input_tokens"] for call in measured) if measured else None,
            "output_tokens": sum(call["output_tokens"] for call in measured) if measured else None,
            "estimated_cost": sum(priced) if priced else None, "priced_calls": len(priced),
            "model_calls": calls,
        }
