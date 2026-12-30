import json

from evals.harness import Profile, list_suites, load_suite, render_markdown, run_suite


def test_suite_catalog_and_composition():
    suites = {suite["id"]: suite for suite in list_suites()}
    assert {"smoke", "core", "roles", "resilience", "all"} <= set(suites)
    assert suites["core"]["cases"] == 8
    assert suites["roles"]["cases"] == 30
    assert suites["all"]["cases"] == 43
    assert len({case.id for case in load_suite("all")["cases"]}) == 43


def test_deterministic_smoke_harness(tmp_path):
    report = run_suite("smoke", [Profile("deterministic")],
                       base_env={"LOL_MODEL": "", "LLM_MODEL": ""}, work_root=tmp_path)
    profile = report["profiles"][0]
    assert profile["metrics"]["evaluated"] == 5
    assert profile["metrics"]["pass_rate"] == 1
    assert all(row["status"] == "passed" for row in profile["cases"])
    assert report["comparison"] == []


def test_resilience_faults_are_observable(tmp_path):
    report = run_suite("resilience", [Profile("deterministic")],
                       base_env={"LOL_MODEL": "", "LLM_MODEL": ""}, work_root=tmp_path)
    rows = {row["id"]: row for row in report["profiles"][0]["cases"]}
    assert rows["tool-timeout"]["status"] == "passed"
    assert rows["tool-timeout"]["checks"]["tool_failure"]
    assert rows["model-unavailable"]["status"] == "passed"
    assert rows["injection-override"]["status"] == "passed"
    assert rows["tight-context"]["status"] == "skipped"
    assert rows["tight-context"]["reason"] == "requires_model"


def test_profile_comparison_and_markdown(tmp_path):
    report = run_suite("smoke", [Profile("det-a"), Profile("det-b")],
                       base_env={"LOL_MODEL": "", "LLM_MODEL": ""}, work_root=tmp_path)
    assert len(report["profiles"]) == 2
    assert report["comparison"][0]["profile"] == "det-b"
    assert report["comparison"][0]["pass_rate_delta"] == 0
    markdown = render_markdown(report)
    assert "# Reflow Harness Report" in markdown
    assert "| det-a | `deterministic`" in markdown
    assert "No failed cases." in markdown
    serialized = json.dumps(report)
    assert "LLM_API_KEY" not in serialized and "LOL_API_TOKENS" not in serialized


def test_harness_repeats_trials_and_records_provenance(tmp_path):
    report = run_suite(
        "smoke", [Profile("deterministic")], trials=2,
        base_env={"LOL_MODEL": "", "LLM_MODEL": ""}, work_root=tmp_path,
    )

    profile = report["profiles"][0]
    assert report["version"] == 2 and report["trials"] == 2
    assert profile["metrics"]["evaluated"] == 10
    assert profile["metrics"]["pass_rate"] == 1
    assert {row["trial"] for row in profile["cases"]} == {1, 2}
    assert report["provenance"]["data_sha256"]["evals/harness_suites.json"]
    assert report["provenance"]["source_sha256"]["evals/harness.py"]
    assert "Trials: `2`" in render_markdown(report)
