import json

from evals.retrieval_eval import (
    BASELINE, ROOT, check_baseline, evaluate_retrieval, load_cases, render_markdown,
)
from lol_agent.core.config import Settings
from lol_agent.features.review.service import Service


def test_retrieval_and_citation_eval_meets_baseline(tmp_path):
    cases = load_cases()
    service = Service(Settings(tmp_path))
    report = evaluate_retrieval(service, cases)
    baseline = json.loads(BASELINE.read_text("utf-8"))

    assert report["metrics"]["passed"] is False
    assert report["metrics"]["false_abstention_rate"] <= baseline["maximums"]["false_abstention_rate"]
    assert report["metrics"]["cases"] == len(cases) == 70
    assert set(report["splits"]) == {"dev", "test"}
    assert report["challenges"]["hard_negative"]["abstention_rate"] == 1.0
    for name, minimum in baseline["minimums"].items():
        assert report["metrics"][name] >= minimum, name
    for name, maximum in baseline["maximums"].items():
        assert report["metrics"][name] <= maximum, name
    assert check_baseline(report) == []
    rows = {row["id"]: row for row in report["rows"]}

    match_row = rows["match-cn-15"]
    assert match_row["citation_ids"] == ["CN-REVIEW-001@15m"]
    assert match_row["answer_refs"] == ["CN-REVIEW-001@15m"]
    assert match_row["checks"]["citation_accuracy"] is True
    assert "-1287" in match_row["answer"]

    knowledge_row = rows["gold-definition"]
    assert knowledge_row["direct_rank"] == 1
    assert knowledge_row["e2e_rank"] == 1
    assert "review/gold" in knowledge_row["citation_ids"]

    abstain_row = rows["no-answer-pie"]
    assert abstain_row["citation_ids"] == []
    assert abstain_row["checks"]["abstained"] is True
    assert abstain_row["checks"]["direct_no_hits"] is True
    assert abstain_row["checks"]["no_citations"] is True

    markdown = render_markdown(report)
    assert "# Reflow RAG 检索与引用评测报告" in markdown
    assert "| Recall@1 | 0.849 |" in markdown
    assert "## Splits" in markdown
    assert "`para-top-metrics`" in markdown


def test_checked_in_retrieval_report_has_actual_results():
    report = (ROOT / "evals" / "retrieval_report.md").read_text("utf-8")
    assert report.startswith("# Reflow RAG 检索与引用评测报告")
    for heading in ("Recall@1", "MRR", "Citation accuracy (all checks)",
                    "No-answer abstention rate", "False abstention rate"):
        assert heading in report
    assert "Cases: `70`" in report
    assert "`para-top-metrics`" in report
    assert "`hard-negative-top-skin`" in report
    assert "`match-cn-15`" in report and "`no-answer-skin`" in report
    assert "| 1.000 |" in report
