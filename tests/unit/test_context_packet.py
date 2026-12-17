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
