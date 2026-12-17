from pathlib import Path

from pydantic import BaseModel, Field

from lol_agent.core.config import ContextConfig
from lol_agent.core.message import message_text, model_messages
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.features.review.citations import CITATION, grounded_quantities, valid_inline_citations
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.observability.events import emit

PROMPTS = Path(__file__).with_name("prompts")
MAX_ANSWER_CHARS = 420


class Interpretation(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_ANSWER_CHARS)
    citations: list[str] = Field(min_length=1, max_length=4)


def _source_groups(state):
    match, rag = {}, {}
    for result in state["evidence"]:
        if "source" in result:
            match[result["source"]] = result["text"]
        context = result.get("context") or {}
        if context.get("source") and context.get("text"):
            match[context["source"]] = f"{context.get('position_label', '位置')}赛后数据：{context['text']}"
        for note in [*result.get("hits", []), *result.get("focus_hits", [])]:
            rag[note["id"]] = note["text"]
    return match, rag


def evidence_sources(state):
    match, rag = _source_groups(state)
    return {**rag, **match}


def interpret(chat, state, on_token=None, *, context: ContextConfig | None = None, on_context=None, cancellation=None):
    if not chat:
        return ""
    match, rag = _source_groups(state)
    if not (match or rag):
        return ""
    try:
        prompt = (PROMPTS / "interpret.v1.md").read_text("utf-8")
        if on_token:
            prompt += "\n直接输出复盘正文，不要返回 JSON 或独立引用列表；在相关句末用 [来源ID] 标注引用，至少使用一个 sources 中的原始 ID。"
        packet = ContextPacket.build(context or ContextConfig(), prompt, state, match, rag,
                                     output_schema=None if on_token else Interpretation.model_json_schema())
        emit("context_packet", trace_id=state["trace"], **packet.log_report())
        if on_context is not None:
            on_context(packet.report, state)
        if packet.skip_reason:
            return ""
        messages = model_messages(packet.system, packet.content)
        check_cancelled(cancellation)
        if on_token:
            parts = []
            chunks = iter(chat.stream(messages))
            try:
                for chunk in chunks:
                    check_cancelled(cancellation)
                    text = message_text(chunk)
                    if text:
                        parts.append(text)
            finally:
                if close := getattr(chunks, "close", None):
                    close()
            check_cancelled(cancellation)
            answer = "".join(parts).strip()
            if len(answer) > MAX_ANSWER_CHARS:
                emit("interpretation_too_long", trace_id=state["trace"], characters=len(answer))
                return ""
            if valid_inline_citations(answer, packet.sources):
                if grounded_quantities(answer, packet.sources, CITATION.findall(answer)):
                    on_token(answer)
                    return answer
                emit("unsupported_quantity", trace_id=state["trace"])
            else:
                emit("invalid_citation", trace_id=state["trace"])
            return ""
        result = chat.with_structured_output(Interpretation, method="function_calling").invoke(messages)
        if all(ref in packet.sources for ref in result.citations) and valid_inline_citations(
            result.text, packet.sources, required=False,
        ):
            inline = set(CITATION.findall(result.text))
            if not grounded_quantities(result.text, packet.sources, inline.union(result.citations)):
                emit("unsupported_quantity", trace_id=state["trace"])
                return ""
            remaining = list(dict.fromkeys(ref for ref in result.citations if ref not in inline))
            return " ".join([result.text, *(f"[{ref}]" for ref in remaining)])
        emit("invalid_citation", trace_id=state["trace"])
    except ReviewCancelled:
        raise
    except Exception as exc:
        emit("interpretation_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
    return ""
