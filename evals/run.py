import argparse
import json
import tempfile
from pathlib import Path
from statistics import mean

from lol_agent.features.review.service import Service
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Review
from evals.real_review import evaluate_conversation

ROOT = Path(__file__).resolve().parents[1]


def evaluate(svc, cases):
    match = load_match(ROOT / "examples" / "cn-match.json")
    rows = []
    for case in cases:
        payload = Review(question=case["question"], minute=case.get("minute", 15),
                         match=None if case.get("no_match") else match, plan=case["plan"])
        result = svc.run("eval", case["id"], payload)
        evidence = result["evidence"]
        hits = [doc["id"] for e in evidence for doc in e.get("hits", [])]
        rr = None
        if "relevant" in case:
            rr = 1/(1+hits.index(case["relevant"])) if case["relevant"] in hits else 0
        correct = case["expected"] in result["answer"]
        citation = f"[{case['source']}" in result["answer"] if "source" in case else None
        handled = (
            all("error" in e for e in evidence) if case.get("negative") else all("error" not in e for e in evidence)
        )
        rows.append({"case": case["id"], "correct": correct, "citation": citation, "rr": rr,
                     "tool_successes": sum(e["status"] != "failed" for e in evidence),
                     "complete": correct and citation is not False and handled and not result["pending"],
                     "steps": result["steps"], "successes": sum("error" not in e for e in evidence),
                     "result": result, "question": case["question"]})
    retrieved = [r["rr"] for r in rows if r["rr"] is not None]
    metrics = {"cases": len(rows), "answer_accuracy": mean(r["correct"] for r in rows),
               "task_completion": mean(r["complete"] for r in rows),
               "expected_citation_present": mean(r["citation"] for r in rows if r["citation"] is not None),
               "recall_at_3": mean(rr > 0 for rr in retrieved), "mrr": mean(retrieved),
               "avg_steps": mean(r["steps"] for r in rows),
               "tool_success_rate": sum(r["tool_successes"] for r in rows)/sum(r["steps"] for r in rows),
               "tool_result_rate": sum(r["successes"] for r in rows)/sum(r["steps"] for r in rows)}
    return metrics, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, help="导出每题结果供人工抽检")
    parser.add_argument("--judge-model", help="可选的 LangChain 模型名，用于忠实度抽评")
    parser.add_argument("--configured", action="store_true", help="使用 .env 的模型配置运行评测")
    args = parser.parse_args()
    from dataclasses import replace
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(Path(tmp))
        if args.configured:
            configured = Settings.load()
            settings = replace(configured, data_dir=Path(tmp), memory_backend="sqlite", environment={
                **configured.environment, "LOL_EMBEDDING_CACHE_DIR": str(configured.embedding_cache_dir),
            })
        svc = Service(settings)
        metrics, rows = evaluate(svc, json.loads((ROOT / "evals/cases.json").read_text("utf-8")))
        conversation = evaluate_conversation(svc)
        rows.extend(conversation)
        metrics["real_conversation_turns"] = len(conversation)
        metrics["real_conversation_passed"] = sum(row["complete"] for row in conversation)
        if args.judge_model:
            from evals.judge import grade
            grade(rows, args.judge_model)
            metrics["judge_faithfulness"] = mean(row["judge"]["faithful"] for row in rows)
            metrics["judge_citation_accuracy"] = mean(row["judge"]["citations_support_claims"] for row in rows)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        print(json.dumps(metrics, indent=2))
        baseline = json.loads((ROOT / "evals/baseline.json").read_text("utf-8"))
        if not all(row["complete"] for row in conversation) or any(
                metrics[key] < value for key, value in baseline["minimums"].items()):
            raise SystemExit("评测指标低于基线")


if __name__ == "__main__":
    main()
