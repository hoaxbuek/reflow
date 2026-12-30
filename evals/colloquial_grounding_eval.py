"""冻结口语中文数值接地盲测脚本：测量 grounded_quantities 的漏检率与误拦率。"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from lol_agent.features.review.citations import (
    CITATION,
    grounded_quantities,
    unsupported_quantity_facts,
)

DEFAULT_CASES = Path(__file__).with_name("colloquial_grounding_cases.json")


def evaluate(cases_path: Path = DEFAULT_CASES) -> dict:
    payload = json.loads(cases_path.read_text("utf-8"))
    cases = payload["cases"]
    should_block = 0
    missed = 0
    should_pass = 0
    false_blocked = 0
    by_category: dict[str, dict[str, int]] = defaultdict(
        lambda: {"should_block": 0, "missed": 0, "should_pass": 0, "false_blocked": 0}
    )
    failures = []

    for case in cases:
        answer = case["answer"]
        refs = CITATION.findall(answer)
        sources = {ref: case["source"] for ref in refs} if refs else {"s": case["source"]}
        actual = grounded_quantities(answer, sources, refs or ["s"])
        expected = bool(case["expected_grounded"])
        bucket = by_category[case["category"]]
        if expected:
            should_pass += 1
            bucket["should_pass"] += 1
            if not actual:
                false_blocked += 1
                bucket["false_blocked"] += 1
                failures.append({
                    "id": case["id"],
                    "category": case["category"],
                    "error": "false_block",
                    "answer": answer,
                    "source": case["source"],
                    "bad_facts": unsupported_quantity_facts(answer, sources, refs or ["s"]),
                })
        else:
            should_block += 1
            bucket["should_block"] += 1
            if actual:
                missed += 1
                bucket["missed"] += 1
                failures.append({
                    "id": case["id"],
                    "category": case["category"],
                    "error": "miss",
                    "answer": answer,
                    "source": case["source"],
                    "bad_facts": [],
                })

    return {
        "version": payload.get("version", ""),
        "total": len(cases),
        "should_block": should_block,
        "missed": missed,
        "miss_rate": round(missed / should_block, 4) if should_block else 0.0,
        "should_pass": should_pass,
        "false_blocked": false_blocked,
        "false_block_rate": round(false_blocked / should_pass, 4) if should_pass else 0.0,
        "by_category": {name: dict(stats) for name, stats in sorted(by_category.items())},
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="运行冻结口语中文数值接地盲测")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    report = evaluate(args.cases)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(
        f"cases={report['total']} "
        f"miss={report['missed']}/{report['should_block']} ({report['miss_rate']:.1%}) "
        f"false_block={report['false_blocked']}/{report['should_pass']} "
        f"({report['false_block_rate']:.1%})"
    )
    for name, stats in report["by_category"].items():
        print(
            f"  {name}: miss={stats['missed']}/{stats['should_block']} "
            f"false_block={stats['false_blocked']}/{stats['should_pass']}"
        )


if __name__ == "__main__":
    main()
