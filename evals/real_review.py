from pathlib import Path

from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Review


SAMPLE = Path(__file__).with_name("fixtures") / "cn-review-001.json"


def evaluate_conversation(service):
    """Expected values transcribed from raw participant frames 2 and 6."""
    match = load_match(SAMPLE, opponent_id=6)
    turns = [
        ("15 分钟我差多少钱？", match, 15, 900298, 12736, 14023, -1287),
        ("那 10 分钟呢？", None, 10, 600125, 8037, 10143, -2106),
        ("为什么落后？", None, 10, 600125, 8037, 10143, -2106),
    ]
    results = []
    for question, supplied, minute, ts, own, enemy, delta in turns:
        result = service.run("eval", "cn-real-001", Review(question=question, match=supplied))
        source = f"CN-REVIEW-001@{minute}m"
        expected = {"source": source, "timestamp_ms": ts, "player_gold": own,
                    "opponent_gold": enemy, "gold_delta": delta}
        evidence_ok = any(all(item.get(k) == v for k, v in expected.items()) for item in result["evidence"])
        answer_ok = str(delta) in result["answer"] and f"[{source}]" in result["answer"]
        if question.startswith("为什么"):
            answer_ok = answer_ok and any(word in result["answer"] for word in ("录像", "无法确定", "不能确定", "不足"))
        results.append({"case": "cn-real-001", "question": question, "expected": expected,
                        "complete": evidence_ok and answer_ok, "result": result})
    return results
