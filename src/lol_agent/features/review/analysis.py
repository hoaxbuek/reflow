from dataclasses import replace
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field, ValidationError

from lol_agent.core.config import ContextConfig
from lol_agent.core.message import message_text, model_messages
from lol_agent.features.review.cancellation import ReviewCancelled, check_cancelled
from lol_agent.features.review.citations import (
    CITATION,
    grounded_quantities,
    unsupported_quantity_facts,
    valid_inline_citations,
)
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.observability.events import emit

PROMPTS = Path(__file__).with_name("prompts")
MAX_ANSWER_CHARS = 420
QUICK_ANSWER_CHARS = MAX_ANSWER_CHARS
HEX_ANSWER_CHARS = 680
DETAILED_ANSWER_CHARS = 2400
_DETAILED_HINTS = ("详细", "展开", "具体解释", "深入", "深度", "完整复盘", "全面复盘", "多讲一点", "多分析")
_BRIEF_HINTS = ("简短", "简要", "一句话", "简单说", "brief")


class Interpretation(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_ANSWER_CHARS)
    citations: list[str] = Field(min_length=1, max_length=4)


class HexInterpretation(BaseModel):
    text: str = Field(min_length=1, max_length=HEX_ANSWER_CHARS)
    citations: list[str] = Field(min_length=1, max_length=4)


class DetailedInterpretation(BaseModel):
    """详细复盘档：结构化为总评、关键节点和训练清单，上限放宽到 2600 字符。"""

    text: str = Field(min_length=1, max_length=2600)
    citations: list[str] = Field(min_length=1, max_length=6)


def answer_profile(question: str) -> str:
    """按问题措辞选择答案档位：quick（≤420 字速览）或 detailed（结构化长复盘）。

    玩家明确要简短时永远回到 quick；出现"详细/展开/深入"等措辞才进入 detailed。
    """
    text = question or ""
    if any(hint in text for hint in _BRIEF_HINTS):
        return "quick"
    lowered = text.lower()
    if any(hint in text for hint in _DETAILED_HINTS) or any(
        hint in lowered for hint in ("detailed", "deep dive", "in depth", "elaborate")
    ):
        return "detailed"
    return "quick"


_ROLE_CONTEXT_QUESTION_HINTS = (
    "伤害", "承伤", "输出", "经济", "金币", "补刀", "赛后", "复盘", "提升", "改进", "哪里做得",
    "打得怎么样", "表现", "评价", "视野", "控制", "练什么", "怎么练", "贡献",
)


def should_skip_role_context(question: str, item: dict) -> bool:
    """普通检索命中且问题与赛后指标无关时，不把 role-performance 塞给模型或离线兜底去抢主题。

    knowledge_missing 带 context 的降级场景保留（模型与离线兜底仍需据此解释本局指标并声明缺口）。
    """
    if item.get("code") or item.get("context", {}).get("kind") == "mode":
        return False
    if item.get("matchup_focus"):
        return True
    q = question or ""
    return not any(w in q for w in _ROLE_CONTEXT_QUESTION_HINTS)


def _source_groups(state):
    match, rag = {}, {}
    has_situation = any(item.get("tool") == "situation_at_minute" for item in state.get("evidence", []))
    question = (state.get("request") or {}).get("question") or ""
    for result in state["evidence"]:
        if "source" in result:
            match[result["source"]] = result["text"]
        for sec_id, sec_text in (result.get("situation_sections") or {}).items():
            if isinstance(sec_text, str) and sec_text:
                match[sec_id] = sec_text
        context = result.get("context") or {}
        # 宏观局势与非指标类方法问题混入赛后 role-performance，会触发提示词首条强制写赛后伤害/补刀指标，抢偏主题。
        skip_ctx = has_situation or should_skip_role_context(question, result)
        if not skip_ctx and context.get("source") and context.get("text"):
            label = context.get("label") or f"{context.get('position_label', '位置')}赛后数据"
            match[context["source"]] = f"{label}：{context['text']}"
        if result.get("matchup_focus"):
            ordered = [*result.get("matchup_hits", []), *result.get("hits", []),
                       *result.get("focus_hits", []), *result.get("baseline_hits", []),
                       *result.get("build_hits", [])]
        else:
            ordered = [*result.get("hits", []), *result.get("focus_hits", []),
                       *result.get("baseline_hits", []), *result.get("matchup_hits", []),
                       *result.get("build_hits", [])]
        for note in ordered:
            rag[note["id"]] = note["text"]
    return match, rag


def evidence_sources(state):
    match, rag = _source_groups(state)
    return {**rag, **match}


_BOUNDARY_CHARS = frozenset("\n。！？")


def _next_stream_boundary(buf: str) -> int | None:
    """返回可安全核验切块的末尾索引；未闭合 [ 或未等到引用归属时返回 None 继续缓冲。"""
    i = 0
    n = len(buf)
    in_bracket = False
    while i < n:
        ch = buf[i]
        if ch == "[":
            in_bracket = True
            i += 1
            continue
        if ch == "]":
            in_bracket = False
            i += 1
            continue
        if in_bracket or ch not in _BOUNDARY_CHARS:
            i += 1
            continue
        pos = i + 1
        while True:
            ws = pos
            while ws < n and buf[ws] in " \t":
                ws += 1
            if ws < n and buf[ws] == "[":
                close = buf.find("]", ws + 1)
                if close == -1:
                    return None
                pos = close + 1
                continue
            break
        end = pos
        candidate = buf[:end]
        if not CITATION.search(candidate):
            # 引用常统一放在段末：无引用的分句先留在缓冲里，与后续带引用分句一起核验。
            i = end
            in_bracket = False
            continue
        if buf[end:].strip() or candidate.endswith("]"):
            return end
        # 末尾停在裸标点上时等下一个 token，确认后面是否紧跟 [来源ID]。
        return None
    return None


def _segment_issue(segment: str, sources: dict) -> tuple[str | None, list[str]]:
    if not valid_inline_citations(segment, sources, required=False):
        return "invalid_citation", []
    refs = CITATION.findall(segment)
    if not grounded_quantities(segment, sources, refs):
        return "unsupported_quantity", unsupported_quantity_facts(segment, sources, refs)
    return None, []


def _stream_feedback(error_kind: str, profile: str, limit: int, draft_raw: str, bad_facts: list[str]) -> str:
    if error_kind == "too_long":
        if profile == "detailed":
            return (
                f"上一稿 {len(draft_raw)} 字，超过详细复盘上限 {DETAILED_ANSWER_CHARS} 字。"
                "请压缩到 1800 字以内：总评一段、关键节点每段一个时刻、训练清单一段，引用规则不变。"
            )
        target = max(260, limit - 80)
        return (
            f"上一稿 {len(draft_raw)} 字，超过硬上限 {limit} 字。"
            f"请压缩到 {target} 字以内（保留用户问到的要点，精简铺垫），"
            "优先保留最关键事实与引用，引用规则不变。"
        )
    if error_kind == "unsupported_quantity":
        if profile == "detailed":
            return (
                f"上一稿含有引用来源未支撑的量：{'、'.join(bad_facts[:3])}。详细复盘不是补充示例数字："
                "每个判断只能写成两种形态之一——引用 sources 已有的数值，"
                "或明确写「待核对：需要什么回合/事件/录像来验证什么」。"
                "一律不出现来源之外的秒数、次数、比例或金额，引用规则不变。"
            )
        return (
            f"上一稿含有引用来源未支撑的量：{'、'.join(bad_facts[:3])}。不要新造秒数、人数、次数、比例或金额；"
            "删掉这些量或改写成可观察条件（队友是否到位、是否首次接触、撤退是否受阻）。只保留来源已有的数值，"
            f"正文控制在 260 字以内，引用规则不变。"
        )
    return (
        "上一稿引用了 sources 之外的标识，或混用了方括号，或正文缺少有效引用。"
        "请完整重写正文；只把 sources 的原始键逐个放进方括号，"
        "每个含数值的句子都紧跟对应来源引用，不要使用数字编号或其他括号标签，不要输出 JSON。"
    )


def _stream_once(chat, messages, sources, limit, push, progress, cancellation):
    """消费一轮 chat.stream：仅推送已通过引用与数值门禁的块，返回 (正文或错稿, 错误类别, 坏数值)。"""
    raw_parts = []
    raw_len = 0
    pending = ""
    emitted_chars = 0
    answer_parts = []

    def accept(raw_segment, *, final=False):
        nonlocal emitted_chars
        segment = raw_segment.lstrip() if not answer_parts else raw_segment
        if final:
            segment = segment.rstrip()
        if not segment.strip():
            return None, []
        kind, bad = _segment_issue(segment, sources)
        if kind:
            return kind, bad
        if emitted_chars + len(segment) > limit:
            return "too_long", []
        progress("verifying")
        answer_parts.append(segment)
        emitted_chars += len(segment)
        push(segment)
        return None, []

    chunks = iter(chat.stream(messages))
    try:
        for chunk in chunks:
            check_cancelled(cancellation)
            text = message_text(chunk)
            if not text:
                continue
            raw_parts.append(text)
            raw_len += len(text)
            pending += text
            if raw_len > limit and len("".join(raw_parts).strip()) > limit:
                return "".join(raw_parts).strip(), "too_long", []
            while True:
                end = _next_stream_boundary(pending)
                if end is None:
                    break
                piece, pending = pending[:end], pending[end:]
                kind, bad = accept(piece)
                if kind:
                    return "".join(raw_parts).strip(), kind, bad
    finally:
        if close := getattr(chunks, "close", None):
            close()
    check_cancelled(cancellation)
    kind, bad = accept(pending, final=True)
    if kind:
        return "".join(raw_parts).strip(), kind, bad
    answer = "".join(answer_parts)
    if not answer or not valid_inline_citations(answer, sources):
        return "".join(raw_parts).strip(), "invalid_citation", []
    if not grounded_quantities(answer, sources, CITATION.findall(answer)):
        bad = unsupported_quantity_facts(answer, sources, CITATION.findall(answer))
        return answer, "unsupported_quantity", bad
    return answer, None, []


def interpret(chat, state, on_token=None, *, context: ContextConfig | None = None, on_context=None, cancellation=None,
              on_progress=None, on_reset=None):
    if not chat:
        return ""
    match, rag = _source_groups(state)
    if not (match or rag):
        return ""
    unretracted = False
    last_progress = None

    def push(text):
        nonlocal unretracted
        on_token(text)
        unretracted = True

    def reset_draft(reason):
        nonlocal unretracted
        if unretracted:
            if on_reset is not None:
                on_reset(reason)
            unretracted = False

    def progress(stage):
        nonlocal last_progress
        if on_progress is not None and (stage == "retrying" or stage != last_progress):
            last_progress = stage
            on_progress(stage)

    try:
        profile = answer_profile(str((state.get("request") or {}).get("question") or ""))
        is_hex_cards = any((item.get("retrieval") or {}).get("hex101") for item in state.get("evidence", []))
        limit = (DETAILED_ANSWER_CHARS if profile == "detailed"
                 else HEX_ANSWER_CHARS if is_hex_cards else QUICK_ANSWER_CHARS)
        schema = (DetailedInterpretation if profile == "detailed"
                  else HexInterpretation if is_hex_cards else Interpretation)
        prompt = (PROMPTS / ("interpret_detailed.v1.md" if profile == "detailed" else "interpret.v1.md")).read_text(
            "utf-8"
        )
        emit("answer_profile", trace_id=state["trace"], profile=profile, limit=limit)
        if on_token:
            prompt += (
                "\n直接输出复盘正文，不要返回 JSON 或独立引用列表；在相关句末用 [来源ID] 标注引用，至少使用一个 "
                "sources 中的原始 ID。"
                "\n每个含数字的句子都在句内带上对应 [来源ID] 后再收尾，不要跨句共用引用。"
            )
        game_modes = list(dict.fromkeys(
            mode["text"] for item in state["evidence"]
            for mode in [item.get("game_mode") or {}]
            if mode.get("text")
        ))
        context_config = context or ContextConfig()
        if profile == "detailed":
            # 详细档 prompt 更长，默认 2600 的 system 预算会把它整体裁掉。
            context_config = replace(context_config, system_tokens=max(context_config.system_tokens, 4200))
        if any(item.get("tool") == "situation_at_minute" for item in state["evidence"]):
            prompt += (
                "\n本题问的是第 M 分钟地图局势（直接围绕该时刻作答，不要展开赛后整局指标，不要复述长篇方法原文）：\n"
                "围绕玩家问题用两三句短话回答：先给明确结论或倾向（纯问位置/技能就直接报位置和技能配置），"
                "再写两至三个账本中的具体依据并逐句标 [来源ID]，最后给一个继续或停止的条件（纯问事实可省略建议），"
                "全文 300 字以内。\n"
                "格式与边界：方括号只能用来写来源ID，正文其他标签一律用【】或圆括号。"
                "写经济差/补刀差用“经济差 X 金币”或“补刀差 X 刀”（X 带正负号，数字前不要插约/为/值等字），"
                "或写“落后 N 金币/补刀”。"
                "若 sources 含 @method-frame- 来源块，它已按本局位置、英雄类型与阶段配好打法原则，"
                "直接据其判断（不整段照抄）。"
                "【官方事实】可直接陈述；【规则推算】保留“推算”字样；【位置代理】不得写成确定兵线；"
                "静态基础冷却不能写成当前剩余冷却，只有【画面观察】读到的冷却数字才可作为该截图时刻读数并引用画面来源。"
                "位置只是采样瞬间；无同时段画面就一句话说明未做画面核验。\n"
            )
            context_config = replace(context_config, system_tokens=max(context_config.system_tokens, 4400),
                                     match_tokens=max(context_config.match_tokens, 13000))
        if (state.get("request") or {}).get("match") and any(r.get("matchup_focus") for r in state.get("evidence", [])):
            prompt += "\n注意：本局对局与分路已加载，不要说“缺少分路确认”或“请提供具体对局”；胜率是版本聚合参考。\n"
            context_config = replace(context_config, system_tokens=max(context_config.system_tokens, 3200))
        if any((item.get("retrieval") or {}).get("hex101") for item in state.get("evidence", [])):
            prompt += ("\n海克斯强化卡是 101 版本聚合统计推荐而非本局已选强化：按卡上的官方档位和数值给出优先推荐，"
                       "引用胜率与场次照原文写并标明版本与来源；不要自算百分比差值，不要写成玩家本局已经选了该强化。\n")
            if any("@picked-augments" in key for key in match):
                prompt += (
                    "上下文中的「本局已选强化」来源块（键名含 @picked-augments）是本局玩家真实已选强化的官方事实，"
                    "点评本局选择时直接引用它，不要声称本局强化未核对；其中的胜率数字同样只是 101 版本聚合。\n"
                )
            context_config = replace(context_config, system_tokens=max(context_config.system_tokens, 3400),
                                     rag_tokens=max(context_config.rag_tokens, 5200),
                                     match_tokens=max(context_config.match_tokens, 4600))
        if any("@picked-augments" in key for key in match):
            context_config = replace(context_config, match_tokens=max(context_config.match_tokens, 4600))
        packet = ContextPacket.build(context_config, prompt, state, match, rag,
                                     output_schema=None if on_token else schema.model_json_schema(),
                                     game_modes=game_modes, profile=profile)
        emit("context_packet", trace_id=state["trace"], **packet.log_report())
        if on_context is not None:
            on_context(packet.report, state)
        if packet.skip_reason:
            return ""
        base_messages = model_messages(packet.system, packet.content)
        feedback = ""
        previous_draft: str | None = None
        # 速览档单次成本低、且推理型模型常在第 3 轮才收敛，多给一轮；
        # 详细档单次 6k-13k token，重试保持两轮以控制成本。
        attempts = 2 if profile == "detailed" else 3
        for attempt in range(attempts):
            check_cancelled(cancellation)
            # 只保留最近一轮错稿+反馈：system -> human -> ai(上一稿) -> human(反馈)
            messages = list(base_messages)
            if feedback and previous_draft:
                messages = [*base_messages, AIMessage(content=previous_draft), HumanMessage(content=feedback)]
            try:
                if on_token:
                    progress("drafting")
                    out_text, error_kind, bad_facts = _stream_once(
                        chat, messages, packet.sources, limit, push, progress, cancellation
                    )
                    if error_kind is None:
                        return out_text
                    previous_draft = out_text or "（上一稿未输出正文）"
                    if error_kind == "too_long":
                        emit("interpretation_too_long", trace_id=state["trace"], characters=len(out_text))
                    elif error_kind == "unsupported_quantity":
                        emit("unsupported_quantity", trace_id=state["trace"], attempt=attempt + 1,
                             facts=bad_facts[:4])
                    else:
                        emit("invalid_citation", trace_id=state["trace"], attempt=attempt + 1)
                    feedback = _stream_feedback(error_kind, profile, limit, out_text, bad_facts)
                    reset_draft(error_kind)
                    if attempt + 1 < attempts:
                        progress("retrying")
                    continue

                try:
                    result = chat.with_structured_output(schema, method="function_calling").invoke(messages)
                except ValidationError:
                    emit("interpretation_invalid_schema", trace_id=state["trace"], attempt=attempt + 1)
                    if profile == "detailed":
                        feedback = ("上一稿未通过结构或长度校验（text 不得超过 2600 字符，citations 为 1 至 6 个）。"
                                    "请按详细复盘结构（总评、关键节点、训练清单）压缩正文，"
                                    "只使用 sources 的原始键作为引用后按 schema 重新输出。")
                    else:
                        feedback = (
                            f"上一稿未通过结构或长度校验"
                            f"（text 不得超过 {MAX_ANSWER_CHARS} 字符，citations 为 1 至 4 个）。"
                            "请把正文压缩到 420 字符以内的两至三个短段，只使用 sources 的原始键作为引用后按 "
                            "schema 重新输出。"
                        )
                    previous_draft = "（上一稿未返回符合 schema 的结构化文本）"
                    continue
                if result is None:
                    emit("interpretation_invalid_schema", trace_id=state["trace"], attempt=attempt + 1)
                    if profile == "detailed":
                        feedback = ("上一稿未返回结构化结果。请只按 schema 返回 text（不超过 2600 字符）和 "
                                    "1 至 6 个 sources 原始键组成的 citations，不要多余解释。")
                    else:
                        feedback = (
                            f"上一稿未返回结构化结果。请只按 schema 返回 text（不超过 {MAX_ANSWER_CHARS} 字符）和 "
                            "1 至 4 个 sources 原始键组成的 citations，不要多余解释。"
                        )
                    previous_draft = "（上一稿未返回结构化结果）"
                    continue
                if all(ref in packet.sources for ref in result.citations) and valid_inline_citations(
                    result.text, packet.sources, required=False,
                ):
                    inline = set(CITATION.findall(result.text))
                    if grounded_quantities(result.text, packet.sources, inline.union(result.citations)):
                        remaining = list(dict.fromkeys(ref for ref in result.citations if ref not in inline))
                        return " ".join([result.text, *(f"[{ref}]" for ref in remaining)])
                    bad_facts = unsupported_quantity_facts(
                        result.text, packet.sources, set(inline).union(result.citations)
                    )
                    emit("unsupported_quantity", trace_id=state["trace"], attempt=attempt + 1, facts=bad_facts[:4])
                    if profile == "detailed":
                        feedback = (
                            f"上一稿含有引用来源未支撑的量：{'、'.join(bad_facts[:3])}。详细复盘不是补充示例数字："
                            "每个判断只能写成两种形态之一——引用 sources 已有的数值，"
                            "或明确写「待核对：需要什么回合/事件/录像来验证什么」。"
                            "一律不出现来源之外的秒数、次数、比例或金额，并更新 citations。"
                        )
                    else:
                        feedback = (
                            f"上一稿含有引用来源未支撑的量：{'、'.join(bad_facts[:3])}。删掉这些量或改写成可观察行为条件，"
                            "只保留 sources 已有的数值，正文压缩到 260 字以内，并更新 citations。"
                        )
                    previous_draft = result.text
                    continue
                emit("invalid_citation", trace_id=state["trace"], attempt=attempt + 1)
                feedback = (
                    "上一稿 citations 或正文引用不在 sources 中。请按原 schema 重新输出；citations "
                    "与正文方括号只能使用 sources 的原始键。"
                )
                previous_draft = result.text
                continue
            except ReviewCancelled:
                raise
            except Exception as exc:
                emit("interpretation_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
                reset_draft("fallback")
                return ""
        reset_draft("fallback")
        return ""
    except ReviewCancelled:
        raise
    except Exception as exc:
        emit("interpretation_fallback", trace_id=state["trace"], error_type=type(exc).__name__)
        reset_draft("fallback")
        return ""
