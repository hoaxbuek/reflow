import json
import re
from dataclasses import dataclass
from typing import Callable

from lol_agent.core.config import ContextConfig
from lol_agent.features.review.context import RECENT_TURNS, prompt_context


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _counter(encoding: str):
    if encoding:
        try:
            import tiktoken

            tokenizer = tiktoken.get_encoding(encoding)
            return f"tiktoken:{encoding}", lambda text: len(tokenizer.encode_ordinary(text)), None
        except (ImportError, ValueError, OSError):
            return "utf8_bytes_estimate", lambda text: len(text.encode("utf-8")), "encoding_unavailable"
    return "utf8_bytes_estimate", lambda text: len(text.encode("utf-8")), None


@dataclass(frozen=True)
class _Item:
    key: str
    value: object
    ref: str
    excerpt: object | None = None


def _clip(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length - 1] + "…"


def _first_sentence(text: str) -> str | None:
    match = re.search(r"[。！？!?]|\.(?=\s|$)|\n", text.strip()[:180])
    if match and match.start() >= 15:
        sentence = text.strip()[:match.end()].strip()
        return sentence if len(sentence) < len(text) else None
    return None


def _history_items(state: dict) -> list[_Item]:
    items = []
    if note := state.get("previous_task_note"):
        excerpt = {**note, **{field: note[field][:2] for field in ("conclusion", "blocker", "action")}}
        items.append(_Item("previous_task_note", note, "previous_task_note", excerpt if excerpt != note else None))
    for index, turn in reversed(list(enumerate(state.get("history", [])[-RECENT_TURNS:]))):
        raw = {key: turn[key] for key in ("question", "answer")}
        excerpt = {"question": _clip(raw["question"], 120), "answer": _clip(raw["answer"], 220)}
        key = f"recent:{index}"
        items.append(_Item(key, raw, turn.get("trace_id", key), excerpt if excerpt != raw else None))
    for index, summary in reversed(list(enumerate(prompt_context(state)["earlier_turns"]))):
        key = f"summary:{index}"
        items.append(_Item(key, summary, summary.get("trace_id", key)))
    return items


def _history_payload(values: dict) -> dict:
    if not values:
        return {}
    def turns(prefix):
        ordered = sorted((int(key[len(prefix):]), value) for key, value in values.items() if key.startswith(prefix))
        return [value for _, value in ordered]

    conversation = {"recent_turns": turns("recent:"), "earlier_turns": turns("summary:")}
    if "previous_task_note" in values:
        conversation["task_note"] = values["previous_task_note"]
    return {"conversation": conversation}


def _pack(items: list[_Item], budget: int, count: Callable[[str], int], render=dict):
    def size(values):
        return count(_json(render(values))) if values else 0

    original = size({item.key: item.value for item in items})
    kept = {}
    selected = []
    dropped = []
    compressed = []
    for item in items:
        if budget == 0:
            dropped.append({"ref": item.ref, "reason": "section_disabled"})
            continue
        candidate = {**kept, item.key: item.value}
        if size(candidate) <= budget:
            kept = candidate
            selected.append(item.ref)
            continue
        if item.excerpt is not None:
            candidate = {**kept, item.key: item.excerpt}
            if size(candidate) <= budget:
                kept = candidate
                selected.append(item.ref)
                compressed.append(
                    {
                        "ref": item.ref,
                        "strategy": "excerpt",
                        "original_tokens": count(_json(item.value)),
                        "used_tokens": count(_json(item.excerpt)),
                        "result": item.excerpt,
                    }
                )
                continue
        reason = "item_exceeds_budget" if size({item.key: item.value}) > budget else "budget_exhausted"
        dropped.append({"ref": item.ref, "reason": reason})
    return render(kept), {"budget_tokens": budget, "original_tokens": original, "used_tokens": size(kept),
                          "kept": selected, "dropped": dropped, "compressed": compressed}


def _required(ref: str, text: str, budget: int, count: Callable[[str], int]) -> dict:
    tokens = count(text)
    fits = tokens <= budget
    return {"budget_tokens": budget, "original_tokens": tokens, "used_tokens": tokens if fits else 0,
            "kept": [ref] if fits else [], "dropped": [] if fits else [{"ref": ref, "reason": "required_over_budget"}],
            "compressed": []}


@dataclass(frozen=True)
class ContextPacket:
    system: str
    content: str
    sources: dict[str, str]
    report: dict
    skip_reason: str | None

    @classmethod
    def build(cls, config: ContextConfig, system: str, state: dict, match: dict[str, str], rag: dict[str, str],
              *, output_schema: dict | None = None, game_modes: list[str] | None = None, profile: str = "full"):
        method, count, tokenizer_fallback = _counter(config.encoding)
        question = {"question": state["request"]["question"]}
        if game_modes:
            question["game_mode"] = game_modes
        sections = {"system": _required("system", system, config.system_tokens, count),
                    "question": _required("question", _json(question), config.question_tokens, count)}
        match_items = list(match.items())
        if profile == "quick":
            # quick 档优先装入 Python 预计算的赛后/模式事实，并把 RAG 候选收窄到最相关的 2 条。
            match_items.sort(key=lambda kv: 0 if kv[0].endswith(("@role-performance", "@mode-review")) else 1)
        rag_items = [_Item(key, value, key, _first_sentence(value)) for key, value in rag.items() if key not in match]
        rag_overflow = []
        if profile == "quick":
            rag_items, rag_overflow = rag_items[:2], rag_items[2:]
        match_sources, sections["match"] = _pack([_Item(key, value, key) for key, value in match_items],
                                                  config.match_tokens, count)
        rag_sources, sections["rag"] = _pack(rag_items, config.rag_tokens, count)
        sections["rag"]["dropped"].extend(
            {"ref": item.ref, "reason": "quick_topk_limit"} for item in rag_overflow
        )
        sections["rag"]["dropped"].extend(
            {"ref": key, "reason": "duplicate_match_source"} for key in rag if key in match
        )
        history, sections["history"] = _pack(_history_items(state), config.history_tokens, count, _history_payload)
        sources = {**match_sources, **rag_sources}
        content = _json({**question, "sources": sources, **history})
        reason = next((f"{name}_over_budget" for name in ("system", "question") if sections[name]["dropped"]), None)
        if not reason and not sources:
            reason = "no_evidence_in_budget"
        report = {"counting": method, "tokenizer_fallback": tokenizer_fallback, "sections": sections,
                  "message_text_tokens": count(system) + count(content) if reason is None else 0,
                  "output_schema_tokens": count(_json(output_schema)) if output_schema and reason is None else 0,
                  "rolling_summary": history.get("conversation", {}).get("earlier_turns", []), "skip_reason": reason}
        return cls(system, content, sources, report, reason)

    def log_report(self) -> dict:
        # The owner-scoped trace holds excerpts. Application logs contain only accounting and references.
        sections = {name: {**section, "compressed": [{key: value for key, value in item.items() if key != "result"}
                                                       for item in section["compressed"]]}
                    for name, section in self.report["sections"].items()}
        return {**{key: value for key, value in self.report.items() if key != "rolling_summary"}, "sections": sections}
