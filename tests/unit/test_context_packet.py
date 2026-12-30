import json

from lol_agent.core.config import ContextConfig
from lol_agent.features.review.context_packet import ContextPacket


def test_context_packet_accounts_for_sections_and_keeps_only_fitting_evidence():
    config = ContextConfig(system_tokens=40, question_tokens=80, match_tokens=60, rag_tokens=55, history_tokens=330)
    rag_excerpt = "Use the same timestamp for both players."
    state = {"request": {"question": "15 minute gold?"}, "history": [
        {"trace_id": "previous-turn", "question": "What was the result?", "answer": "a" * 2000},
    ]}
    packet = ContextPacket.build(
        config, "protected system prompt", state,
        {"match@15m": "Gold difference +50", "very-large-fact": "m" * 300},
        {"rag-1": rag_excerpt + " " + "r" * 300}, output_schema={"type": "object"},
    )
    assert packet.skip_reason is None
    sections = packet.report["sections"]
    assert set(sections) == {"system", "question", "match", "rag", "history"}
    assert all(section["used_tokens"] <= section["budget_tokens"] for section in sections.values())
    assert packet.report["message_text_tokens"] == len(packet.system.encode()) + len(packet.content.encode())
    assert packet.report["output_schema_tokens"] > 0
    assert sections["match"]["dropped"] == [{"ref": "very-large-fact", "reason": "item_exceeds_budget"}]
    assert sections["rag"]["compressed"][0]["result"] == rag_excerpt
    assert sections["history"]["compressed"][0]["ref"] == "previous-turn"
    assert rag_excerpt not in json.dumps(packet.log_report())
    content = json.loads(packet.content)
    assert content["sources"] == {"match@15m": "Gold difference +50", "rag-1": rag_excerpt}
    assert len(content["conversation"]["recent_turns"][0]["answer"]) == 220


def test_context_packet_rejects_mandatory_overflow_and_tracks_disabled_sections():
    packet = ContextPacket.build(ContextConfig(system_tokens=2, rag_tokens=0), "guardrails",
                                 {"request": {"question": "问题"}}, {"match": "verified value"}, {"rag": "note"})
    assert packet.skip_reason == "system_over_budget" and packet.report["message_text_tokens"] == 0
    assert packet.report["sections"]["system"]["dropped"][0]["reason"] == "required_over_budget"
    assert packet.report["sections"]["rag"]["dropped"] == [{"ref": "rag", "reason": "section_disabled"}]


def test_quick_profile_keeps_top2_rag_and_prioritizes_precomputed_match_facts():
    config = ContextConfig(match_tokens=180, rag_tokens=4000)
    match = {
        "m@1m": "普通快照 " + "x" * 60,
        "m@role-performance": "预计算事实：" + "a" * 40,
    }
    rag = {f"rag-{i}": f"第{i}条知识。" + "y" * 30 for i in range(5)}
    packet = ContextPacket.build(config, "sys", {"request": {"question": "复盘"}}, match, rag, profile="quick")

    # rag 只保留最相关的前 2 条，其余以 quick_topk_limit 明确记入 dropped。
    rag_kept = [k for k in packet.sources if k.startswith("rag-")]
    assert rag_kept == ["rag-0", "rag-1"]
    overflow_dropped = [d for d in packet.report["sections"]["rag"]["dropped"] if d["reason"] == "quick_topk_limit"]
    assert [d["ref"] for d in overflow_dropped] == ["rag-2", "rag-3", "rag-4"]

    # match 预算有限时优先装入预计算事实（m@role-performance 排在普通快照前）。
    assert "m@role-performance" in packet.sources


def test_default_profile_unchanged_keeps_all_fitting_rag():
    config = ContextConfig(rag_tokens=4000)
    rag = {f"rag-{i}": "短知识。" for i in range(5)}
    packet = ContextPacket.build(config, "sys", {"request": {"question": "复盘"}}, {}, rag)
    assert len([k for k in packet.sources if k.startswith("rag-")]) == 5
    assert all(d["reason"] != "quick_topk_limit" for d in packet.report["sections"]["rag"]["dropped"])
