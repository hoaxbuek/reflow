from langchain_core.messages import AIMessageChunk

from lol_agent.features.review.analysis import (
    DETAILED_ANSWER_CHARS,
    DetailedInterpretation,
    Interpretation,
    answer_profile,
    interpret,
)

_EVIDENCE = [{"tool": "lane_gold", "status": "ok", "source": "src-1", "text": "10 分钟累计经济 5000 金币。"}]

_LONG_REVIEW = (
    "总评：这局的问题不在对线期，而在中期把节奏让了回去。10 分钟累计经济 5000 金币，属于偏保守的一档 [src-1]。"
    "关键节点一：前期对线没有崩。10 分钟累计经济 5000 金币说明补刀和换血都没有明显落后 [src-1]，"
    "真正的问题从回城节点开始：回城时机让兵线进塔，接下来的线都吃得不完整，经济曲线在中段没有继续增长 [src-1]。"
    "关键节点二：资源置换偏慢。对照 10 分钟累计经济 5000 金币这条线，中期的金币增长几乎没有变化 [src-1]，"
    "说明支援和回线的取舍一直偏保守，对面则在小规模团里持续拿收益 [src-1]。若对面继续放线换资源，就止损回防，"
    "不要追着接团 [src-1]。"
    "训练清单：优先复盘自己的回城时机，核对每次回城前兵线位置，之后先推线再回城；"
    "回看中期每波团战的参团与收益，若连续支援没有换来资源就停止跟随，改为推线施压 [src-1]。"
    "同时核对团战开始前的视野布置，确认河道与三角草的控制在接团前完成，没做完就先补视野再考虑开团 [src-1]。"
)


def test_answer_profile_defaults_to_quick_and_detects_detailed():
    assert answer_profile("怎么复盘？") == "quick"
    assert answer_profile("简短说说经济差") == "quick"
    assert answer_profile("") == "quick"
    assert answer_profile("详细复盘一下这局") == "detailed"
    assert answer_profile("展开讲讲中期视野") == "detailed"
    assert answer_profile("深入分析下对线") == "detailed"
    assert answer_profile("give me a detailed review") == "detailed"
    # 玩家同时要"详细"和"简短"时，简短优先。
    assert answer_profile("简短但详细地说") == "quick"


def test_detailed_profile_uses_detailed_schema_and_keeps_long_answer():
    seen_schemas = []

    class FakeChat:
        def with_structured_output(self, schema, method=None):
            seen_schemas.append(schema)

            class Invoke:
                def invoke(self, messages):
                    return DetailedInterpretation(text=_LONG_REVIEW, citations=["src-1"])

            return Invoke()

    answer = interpret(FakeChat(), {
        "trace": "detailed-structured",
        "request": {"question": "详细复盘这局"},
        "evidence": _EVIDENCE,
    })

    assert seen_schemas == [DetailedInterpretation]
    assert len(answer) > 420
    assert answer == _LONG_REVIEW


def test_detailed_stream_over_limit_compresses_with_structure_feedback():
    drafts = ["关键节点。" * 800 + " [src-1]", _LONG_REVIEW]
    messages_seen = []

    class FakeChat:
        def stream(self, messages):
            messages_seen.append(messages)
            yield AIMessageChunk(content=drafts.pop(0))

    tokens = []
    answer = interpret(FakeChat(), {
        "trace": "detailed-stream",
        "request": {"question": "详细复盘这局"},
        "evidence": _EVIDENCE,
    }, on_token=tokens.append)

    assert answer == _LONG_REVIEW
    assert len(messages_seen) == 2
    feedback = messages_seen[1][-1].content
    assert str(DETAILED_ANSWER_CHARS) in feedback
    assert "训练清单" in feedback
    assert "".join(tokens) == _LONG_REVIEW
    assert len(tokens) > 1


def test_quick_profile_keeps_existing_short_schema():
    seen_schemas = []

    class FakeChat:
        def with_structured_output(self, schema, method=None):
            seen_schemas.append(schema)

            class Invoke:
                def invoke(self, messages):
                    return Interpretation(
                        text="本局十分钟经济偏保守，先把回城前兵线推干净。[src-1]",
                        citations=["src-1"],
                    )

            return Invoke()

    answer = interpret(FakeChat(), {
        "trace": "quick-structured",
        "request": {"question": "怎么复盘？"},
        "evidence": _EVIDENCE,
    })

    assert seen_schemas == [Interpretation]
    assert answer.startswith("本局十分钟经济偏保守")
