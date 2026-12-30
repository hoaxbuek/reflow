"""Deterministic offline evaluation of RAG retrieval and citations.

Measures Recall@K / MRR for known relevant notes, citation presence,
existence, support and quantity grounding, plus no-answer abstention on fixed
questions. No model or network access is required.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Match, Review
from lol_agent.features.review.citations import CITATION, grounded_quantities
from lol_agent.features.review.context import evidence_refs
from lol_agent.features.review.service import Service
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.rag.retrieval import search

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals" / "retrieval_cases.json"
BASELINE = ROOT / "evals" / "retrieval_baseline.json"
MATCH_FILES = {
    "cn-review-001": ROOT / "evals" / "fixtures" / "cn-review-001.json",
    "demo": ROOT / "examples" / "cn-match.json",
}
NO_KNOWLEDGE = "没有匹配到能回答这个问题的资料。"


def load_cases(path=CASES):
    return json.loads(Path(path).read_text("utf-8"))


def _match(name):
    return load_match(MATCH_FILES[name], 6) if name == "cn-review-001" else load_match(MATCH_FILES[name])


def _case_match(case):
    if case["kind"] == "match":
        return _match(case["match"])
    if case.get("position"):
        return Match(match_id=f"RETRIEVAL-{case['id']}", server="HN1",
                     patch=case.get("patch", "general"), player_position=case["position"], frames=[])
    return None


def _rank(hits, relevant):
    for index, ident in enumerate(hits, start=1):
        if ident in relevant:
            return index
    return None


def _row(service, case, k, note_ids):
    match = _case_match(case)
    plan = case.get("plan") or ["search_notes"]
    payload = {"question": case["question"], "plan": plan, "match": match}
    if "minute" in case:
        payload["minute"] = case["minute"]
    result = service.run("retrieval-eval", case["id"], Review(**payload))
    answer = result["answer"]
    citations = result["citations"]
    evidence = result["evidence"]
    e2e_hits, evidence_ids, codes = [], set(), []
    for item in evidence:
        for key in ("hits", "focus_hits"):
            for hit in item.get(key, []):
                if hit["id"] not in e2e_hits:
                    e2e_hits.append(hit["id"])
        evidence_ids.update(evidence_refs(item))
        if item.get("code"):
            codes.append(item["code"])
    relevant = set(case.get("relevant") or [])
    direct_hits = []
    if case["kind"] != "match":
        direct_hits = [note.id for note in search(service.notes, case["question"],
                                                  case.get("patch", "general"), None, k=k,
                                                  position=case.get("position"))]
    direct_rank = _rank(direct_hits, relevant) if relevant else None
    e2e_rank = _rank(e2e_hits, relevant) if relevant else None

    cited_ids = [citation["id"] for citation in citations]
    answer_refs = CITATION.findall(answer)
    valid_catalog = note_ids | evidence_ids
    allowed_refs = set(cited_ids) | evidence_ids
    for citation in citations:
        if citation.get("source"):
            allowed_refs.add(f"{citation['id']} · {citation['source']}")
    source_map = {citation["id"]: citation.get("text", "") for citation in citations}
    source_map.update({f"{citation['id']} · {citation['source']}": citation.get("text", "")
                       for citation in citations if citation.get("source")})
    valid_citations = sum(1 for ident in cited_ids if ident in valid_catalog)
    refs_resolve = bool(answer_refs) and all(ref in allowed_refs for ref in answer_refs)
    grounded = grounded_quantities(answer, source_map, answer_refs) if answer_refs else not citations
    expected = case.get("expected") or []
    expected_answer = all(text in answer for text in expected) if expected else True

    checks = {"expected_answer": expected_answer}
    if case["kind"] == "no_answer":
        abstained = (not direct_hits and not e2e_hits and "knowledge_missing" in codes
                     and not citations and not answer_refs and NO_KNOWLEDGE in answer)
        checks.update({"direct_no_hits": not direct_hits, "e2e_no_hits": not e2e_hits,
                       "no_citations": not citations and not answer_refs, "abstained": abstained})
        passed = all(checks.values())
    else:
        if case["kind"] == "knowledge":
            support = bool(relevant) and any(ident in cited_ids for ident in relevant)
        else:
            citation_text = next((citation.get("text", "") for citation in citations
                                  if citation["id"] == case.get("source")), "")
            support = (case.get("source") in cited_ids
                       and all(text in citation_text for text in expected))
        catalog_valid = all(ident in valid_catalog for ident in cited_ids)
        accuracy = bool(citations) and catalog_valid and refs_resolve and support and grounded
        checks.update({"has_citations": bool(citations), "catalog_valid": catalog_valid,
                       "refs_resolve": refs_resolve, "support": support, "grounded": grounded,
                       "citation_accuracy": accuracy})
        passed = all(checks.values())
    answered = "knowledge_missing" not in codes and NO_KNOWLEDGE not in answer
    return {
        "id": case["id"], "kind": case["kind"], "question": case["question"],
        "split": case.get("split", "dev"), "challenge": case.get("challenge", "seed"),
        "expected_relevant": sorted(relevant), "direct_hits": direct_hits, "e2e_hits": e2e_hits,
        "direct_rank": direct_rank, "e2e_rank": e2e_rank,
        "citation_ids": cited_ids, "answer_refs": answer_refs,
        "valid_citations": valid_citations,
        "checks": checks, "passed": passed, "answered": answered,
        "answer": answer,
    }


def _summarize(rows, k):
    knowledge = [row for row in rows if row["kind"] == "knowledge" and row["expected_relevant"]]
    direct_ranks = [row["direct_rank"] for row in knowledge]
    e2e_ranks = [row["e2e_rank"] for row in knowledge]
    citing = [row for row in rows if row["kind"] != "no_answer"]
    no_answer = [row for row in rows if row["kind"] == "no_answer"]
    total_citations = sum(len(row["citation_ids"]) for row in citing)
    valid_citations = sum(row["valid_citations"] for row in citing)

    def recall(ranks, cutoff):
        return float(mean(1.0 if rank is not None and rank <= cutoff else 0.0
                          for rank in ranks)) if ranks else 0.0

    def mrr(ranks):
        return float(mean(1 / rank if rank else 0.0 for rank in ranks)) if ranks else 0.0

    false_abstentions = [row for row in rows if row["kind"] != "no_answer" and not row["answered"]]
    return {
        "cases": len(rows),
        "retrieval_cases": len(knowledge),
        "recall_at_1": recall(direct_ranks, 1),
        "recall_at_k": recall(direct_ranks, k),
        "mrr": mrr(direct_ranks),
        "e2e_recall_at_k": recall(e2e_ranks, k),
        "e2e_mrr": mrr(e2e_ranks),
        "total_citations": total_citations,
        "citation_valid_rate": valid_citations / total_citations if total_citations else 1.0,
        "citation_ref_rate": float(mean(1.0 if row["checks"]["refs_resolve"] else 0.0 for row in citing))
        if citing
        else 1.0,
        "citation_support_rate": float(mean(1.0 if row["checks"]["support"] else 0.0 for row in citing))
        if citing
        else 1.0,
        "citation_grounded_rate": float(mean(1.0 if row["checks"]["grounded"] else 0.0 for row in citing))
        if citing
        else 1.0,
        "citation_accuracy": float(mean(1.0 if row["checks"]["citation_accuracy"] else 0.0 for row in citing))
        if citing
        else 1.0,
        "abstention_rate": (
            float(mean(1.0 if row["checks"]["abstained"] else 0.0 for row in no_answer)) if no_answer else 1.0
        ),
        "false_abstention_rate": len(false_abstentions) / len(citing) if citing else 0.0,
        "answer_accuracy": (
            float(mean(1.0 if row["checks"]["expected_answer"] else 0.0 for row in rows)) if rows else 0.0
        ),
        "case_pass_rate": float(mean(1.0 if row["passed"] else 0.0 for row in rows)) if rows else 0.0,
        "passed": all(row["passed"] for row in rows),
    }


def evaluate_retrieval(service, cases=None, k=3, provenance=None):
    cases = load_cases() if cases is None else cases
    note_ids = {note.id for note in service.notes}
    rows = [_row(service, case, k, note_ids) for case in cases]
    report = {
        "version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "k": k,
        "metrics": _summarize(rows, k),
        "splits": {
            split: _summarize([row for row in rows if row["split"] == split], k)
            for split in sorted({row["split"] for row in rows})
        },
        "challenges": {
            challenge: _summarize([row for row in rows if row["challenge"] == challenge], k)
            for challenge in sorted({row["challenge"] for row in rows})
        },
        "rows": rows,
    }
    if provenance is not None:
        report["provenance"] = provenance
    return report


def evaluation_provenance(cases_path=CASES):
    try:
        revision = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip()
        dirty = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "--quiet"], check=False
        ).returncode != 0
    except (OSError, subprocess.SubprocessError):
        revision, dirty = "", True
    data_files = [
        Path(cases_path),
        ROOT / "evals/retrieval_seed_cases.json",
        ROOT / "evals/role_cases.json",
        ROOT / "evals/retrieval_paraphrases.json",
        ROOT / "evals/retrieval_hard_negatives.json",
        knowledge_json_path(),
    ]
    code_files = [
        ROOT / "evals/retrieval_eval.py",
        ROOT / "src/lol_agent/rag/retrieval.py",
        ROOT / "src/lol_agent/rag/relevance.py",
        ROOT / "src/lol_agent/features/review/service.py",
        ROOT / "src/lol_agent/features/review/citations.py",
    ]

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "schema_version": 2,
        "code_revision": revision,
        "code_dirty": dirty,
        "python": sys.version.split()[0],
        "retrieval_mode": "keyword-deterministic",
        "data_sha256": {path.name: digest(path) for path in data_files if path.is_file()},
        "source_sha256": {path.name: digest(path) for path in code_files if path.is_file()},
    }


def render_markdown(report):
    metrics = report["metrics"]
    lines = ["# Reflow RAG 检索与引用评测报告", "",
             f"- Generated: `{report['generated_at']}`",
             f"- K: `{report['k']}` · Cases: `{metrics['cases']}`"]
    if report.get("provenance"):
        provenance = report["provenance"]
        lines.append(
            f"- Code: `{provenance['code_revision']}` · dirty: `{provenance['code_dirty']}` "
            f"· mode: `{provenance['retrieval_mode']}`"
        )
    lines.extend(["", "## Metrics", "",
                  "| Metric | Value |", "| --- | ---: |"])
    labels = {
        "recall_at_1": "Recall@1", "recall_at_k": "Recall@K", "mrr": "MRR",
        "e2e_recall_at_k": "End-to-end Recall@K", "e2e_mrr": "End-to-end MRR",
        "retrieval_cases": "Retrieval questions",
        "total_citations": "Total citations",
        "citation_valid_rate": "Citation ID valid rate",
        "citation_ref_rate": "Answer reference consistency",
        "citation_support_rate": "Citation supports answer",
        "citation_grounded_rate": "Quantity grounding rate",
        "citation_accuracy": "Citation accuracy (all checks)",
        "abstention_rate": "No-answer abstention rate",
        "false_abstention_rate": "False abstention rate",
        "answer_accuracy": "Expected answer accuracy",
        "case_pass_rate": "Case pass rate",
        "cases": "Total cases",
    }
    for key, label in labels.items():
        if key not in metrics:
            continue
        value = metrics[key]
        lines.append(f"| {label} | {value:.3f} |" if isinstance(value, float) else f"| {label} | {value} |")
    for group_name, groups in (("Splits", report.get("splits", {})), ("Challenges", report.get("challenges", {}))):
        if not groups:
            continue
        lines.extend(
            [
                "",
                f"## {group_name}",
                "",
                (
                    "| Group | Cases | Retrieval | Recall@K | MRR | Citation accuracy | Abstention | Answer accuracy "
                    "| Pass rate |"
                ),
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for name, values in groups.items():
            lines.append(
                f"| {name} | {values['cases']} | {values['retrieval_cases']} "
                f"| {values['recall_at_k']:.3f} | {values['mrr']:.3f} "
                f"| {values['citation_accuracy']:.3f} | {values['abstention_rate']:.3f} "
                f"| {values['answer_accuracy']:.3f} | {values['case_pass_rate']:.3f} |"
            )
    lines.extend(["", "## Case Results", "",
                  "| Case | Split | Challenge | Kind | Direct hits | Rank | E2E hits | Citations | Passed | Checks |",
                  "| --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- |"])
    for row in report["rows"]:
        checks = ", ".join(f"{name}={'ok' if ok else 'fail'}" for name, ok in row["checks"].items())
        lines.append(
            f"| `{row['id']}` | {row['split']} | {row['challenge']} | {row['kind']} | "
            f"{', '.join(row['direct_hits']) or '-'} | "
            f"{row['direct_rank'] or '-'} | {', '.join(row['e2e_hits']) or '-'} | "
            f"{', '.join(row['citation_ids']) or '-'} | {'yes' if row['passed'] else 'no'} | {checks} |")
    failures = [row for row in report["rows"] if not row["passed"]]
    lines.extend(["", "## Failures", ""])
    if failures:
        for row in failures:
            lines.append(f"- `{row['id']}`: {row['question']}")
    else:
        lines.append("No failed cases.")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Retrieval is evaluated in keyword mode without embeddings or model calls.",
            (
                "- No-answer cases require no direct hits, no end-to-end hits, `knowledge_missing`, no citations and "
                "the standard abstention answer."
            ),
            (
                "- Citation checks verify IDs exist in the retrieved catalog, answer references resolve, "
                "expectations are cited, and numeric claims are grounded in cited text."
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def check_baseline(report, baseline_path=BASELINE):
    baseline = json.loads(Path(baseline_path).read_text("utf-8"))
    failures = [
        f"{key}: {report['metrics'].get(key)} < {minimum}"
        for key, minimum in baseline.get("minimums", {}).items()
        if report["metrics"].get(key, 0) < minimum
    ]
    failures.extend(
        f"{key}: {report['metrics'].get(key)} > {maximum}"
        for key, maximum in baseline.get("maximums", {}).items()
        if report["metrics"].get(key, 0) > maximum
    )
    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reflow RAG retrieval and citation evaluation")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--report", type=Path, help="写入完整 JSON 报告")
    parser.add_argument("--markdown", type=Path, help="写入 Markdown 报告")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--fail-on-baseline", action="store_true")
    args = parser.parse_args(argv)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="reflow-retrieval-") as temporary:
        service = Service(Settings(Path(temporary)))
        try:
            report = evaluate_retrieval(
                service, load_cases(args.cases), provenance=evaluation_provenance(args.cases)
            )
        finally:
            service.close()
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    markdown = render_markdown(report)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(markdown, "utf-8")
    print(json.dumps(report["metrics"], ensure_ascii=False, indent=2))
    if args.fail_on_baseline:
        failures = check_baseline(report, args.baseline)
        if failures:
            for failure in failures:
                print(f"BASELINE FAILURE: {failure}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
