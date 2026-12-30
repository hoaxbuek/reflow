import hashlib
import json
from pathlib import Path

from evals.mode_kb_benchmark import check_baseline, run_benchmark

ROOT = Path(__file__).resolve().parents[2]


def test_mode_kb_dev_benchmark_meets_baseline_and_zero_leak():
    report = run_benchmark()
    assert report["metrics"]["cases"] == 100
    assert report["metrics"]["cross_library_violation_hits"] == 0
    assert report["metrics"]["route_accuracy"] == 1.0
    assert check_baseline(report, ROOT / "evals" / "mode_kb_baseline.json") == []


def test_frozen_heldout_report_matches_cases_and_keeps_real_failures():
    cases_path = ROOT / "evals" / "mode_kb_heldout_cases.json"
    report = json.loads((ROOT / "evals" / "mode_kb_heldout_report.json").read_text("utf-8"))

    assert report["provenance"]["cases_sha256"] == hashlib.sha256(cases_path.read_bytes()).hexdigest()
    assert report["metrics"]["cases"] == 32
    assert report["metrics"]["route_accuracy"] == 1.0
    assert report["metrics"]["cross_library_violation_hits"] == 0
    # Held-out was run once on frozen code: real misses are retained, not edited into a fake 100%.
    expected_failed = [r for r in report["rows"] if not r["strict_pass"]]
    assert len(report["failed_rows"]) == len(expected_failed)
    # Round-1 frozen report before label-priming wording fix is also kept on disk.
    run1 = json.loads((ROOT / "evals" / "mode_kb_heldout_report-run1-frozen.json").read_text("utf-8"))
    assert run1["provenance"]["cases_sha256"] == report["provenance"]["cases_sha256"]
