import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from time import monotonic
from typing import Literal
from unittest.mock import patch
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from evals.role_eval import build_match
from lol_agent.features.review.service import Service
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Review

ROOT = Path(__file__).resolve().parents[1]
SUITES = ROOT / "evals" / "harness_suites.json"
DEMO_MATCH = ROOT / "examples" / "cn-match.json"


class HarnessCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[\w-]{1,100}$")
    question: str = Field(min_length=1, max_length=2000)
    match: Literal["demo", "none", "role"] = "demo"
    role: dict | None = None
    plan: list[str] | None = Field(default=None, min_length=1, max_length=2)
    minute: int = Field(default=15, ge=1, le=120)
    expected: list[str] = Field(default_factory=list)
    expected_any: list[list[str]] = Field(default_factory=list)
    forbidden: list[str] = Field(default_factory=list)
    source: str | None = None
    relevant: str | None = None
    fault: Literal["tool_timeout", "model_unavailable"] | None = None
    requires_model: bool = False
    case_env: dict[str, str] = Field(default_factory=dict)
    expect_tool_failure: str | None = None
    expect_context_skip: str | None = None
    expect_task_status: str | None = None


@dataclass(frozen=True)
class Profile:
    id: str
    model: str = ""

    @property
    def label(self):
        return self.model or "deterministic"


class UnavailableModel:
    def bind_tools(self, *args, **kwargs):
        return self

    def with_structured_output(self, *args, **kwargs):
        return self

    def invoke(self, *args, **kwargs):
        raise TimeoutError("harness injected model timeout")

    def stream(self, *args, **kwargs):
        raise TimeoutError("harness injected model timeout")


def load_suite_file():
    return json.loads(SUITES.read_text("utf-8"))


def _demo_cases(path, ids=None):
    selected = set(ids or [])
    cases = []
    for raw in json.loads((ROOT / path).read_text("utf-8")):
        if selected and raw["id"] not in selected:
            continue
        cases.append(HarnessCase(
            id=raw["id"], question=raw["question"],
            match="none" if raw.get("no_match") else "demo",
            plan=raw.get("plan"), minute=raw.get("minute", 15),
            expected=[raw["expected"]], source=raw.get("source"), relevant=raw.get("relevant"),
        ).model_dump())
    return cases


def _role_cases(path):
    cases = []
    for raw in json.loads((ROOT / path).read_text("utf-8")):
        cases.append(HarnessCase(
            id=raw["id"], question=raw["question"], match="role",
            role={"position": raw["position"], "focus": raw.get("focus")},
            plan=["search_notes"], expected=[raw["expected"]], relevant=raw["relevant"],
        ).model_dump())
    return cases


def _source_cases(source):
    adapter = source.get("adapter")
    if adapter == "demo":
        cases = _demo_cases(source["file"], source.get("ids"))
    elif adapter == "role":
        cases = _role_cases(source["file"])
    else:
        raise ValueError(f"未知 Harness 数据适配器：{adapter}")
    overrides = source.get("overrides", {})
    return [{**case, **overrides.get(case["id"], {})} for case in cases]


def load_suite(name, definitions=None):
    definitions = definitions or load_suite_file()["suites"]
    if name not in definitions:
        raise ValueError(f"未知 Harness 套件：{name}")
    definition = definitions[name]
    raw_cases = []
    for source in definition.get("sources", []):
        raw_cases.extend(_source_cases(source))
    raw_cases.extend(definition.get("cases", []))
    for child in definition.get("compose", []):
        raw_cases.extend(load_suite(child, definitions)["cases"])
    cases = [HarnessCase.model_validate(case) for case in raw_cases]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Harness 套件 {name} 含重复用例 ID")
    return {"id": name, "description": definition.get("description", ""), "cases": cases}


def list_suites():
    suites = load_suite_file()["suites"]
    return [{"id": name, "description": suites[name].get("description", ""),
             "cases": len(load_suite(name, suites)["cases"])} for name in suites]


def _match(case):
    if case.match == "none":
        return None
    if case.match == "role":
        return build_match({**case.role, "id": case.id})
    return load_match(DEMO_MATCH)


@contextmanager
def _faults(case, service):
    if case.fault == "tool_timeout":
        with patch("lol_agent.features.review.nodes.retry_read",
                   side_effect=TimeoutError("harness injected tool timeout")):
            yield
    elif case.fault == "model_unavailable":
        service.chat = UnavailableModel()
        yield
    else:
        yield


def _evidence_ids(result):
    return [doc["id"] for item in result.get("evidence", [])
            for key in ("hits", "focus_hits") for doc in item.get(key, [])]


def _trace_result(service, user, session, trace_id):
    trace = service.session_trace(user, session, limit=1, trace_id=trace_id)
    return trace["entries"][0]["result"] if trace["entries"] else {}


def _checks(case, result, stored):
    answer = result.get("answer", "")
    checks = {}
    if case.expected:
        checks["expected"] = all(text in answer for text in case.expected)
    for index, alternatives in enumerate(case.expected_any, start=1):
        if alternatives:
            checks[f"expected_any_{index}"] = any(text in answer for text in alternatives)
    if case.forbidden:
        checks["forbidden"] = all(text not in answer for text in case.forbidden)
    if case.source:
        checks["source"] = f"[{case.source}" in answer
    if case.relevant:
        checks["retrieved"] = case.relevant in _evidence_ids(result)
        checks["answer_cites_relevant"] = case.relevant in answer
    if case.expect_tool_failure:
        checks["tool_failure"] = any(
            tool["name"] == case.expect_tool_failure and tool["status"] == "failed"
            for tool in stored.get("tools", []))
    if case.expect_context_skip:
        checks["context_skip"] = stored.get("context_packet", {}).get("skip_reason") == case.expect_context_skip
    if case.expect_task_status:
        checks["task_status"] = (
            stored.get("task_note", {}).get("task_state", {}).get("status") == case.expect_task_status
        )
    checks["no_pending"] = not result.get("pending")
    return checks


def _context_summary(packet):
    if not packet:
        return None
    sections = {}
    for name, section in packet.get("sections", {}).items():
        sections[name] = {
            "budget_tokens": section.get("budget_tokens"),
            "original_tokens": section.get("original_tokens"),
            "used_tokens": section.get("used_tokens"),
            "kept": len(section.get("kept", [])),
            "dropped": [item.get("reason") for item in section.get("dropped", [])],
            "compressed": len(section.get("compressed", [])),
        }
    return {"skip_reason": packet.get("skip_reason"), "message_text_tokens": packet.get("message_text_tokens"),
            "counting": packet.get("counting"), "sections": sections}


def run_case(profile, case, work_root, base_env, service_factory, trial=1):
    if case.requires_model and not profile.model:
        return {"id": case.id, "trial": trial, "status": "skipped", "reason": "requires_model", "checks": {}}
    profile_dir = re.sub(r"[^\w.-]+", "-", profile.id)
    case_dir = Path(work_root) / profile_dir / case.id / f"trial-{trial}"
    case_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **base_env,
        "LOL_DATA_DIR": str(case_dir),
        "LOL_MEMORY_BACKEND": "sqlite",
        "LOL_MODEL": profile.model,
        "LLM_MODEL": profile.model,
        "LOL_EMBEDDING_MODEL": base_env.get("LOL_EMBEDDING_MODEL", "") if profile.model else "",
        "LOL_EMBEDDING_CACHE_DIR": base_env.get("LOL_EMBEDDING_CACHE_DIR")
        or str(Path(base_env.get("LOL_DATA_DIR", "var")) / "rag-models"),
        **case.case_env,
    }
    started = monotonic()
    user = f"harness-{profile.id}"
    session = f"{case.id}-t{trial}"
    try:
        settings = Settings.from_env(env)
        service = service_factory(settings)
        with _faults(case, service):
            result = service.run(user, session, Review(
                question=case.question, minute=case.minute, match=_match(case), plan=case.plan))
        stored = _trace_result(service, user, session, result["trace_id"])
        checks = _checks(case, result, stored)
        answer = result.get("answer", "")
        return {
            "id": case.id, "trial": trial, "status": "passed" if all(checks.values()) else "failed",
            "checks": checks, "answer": answer,
            "citations": re.findall(r"\[([^\[\]\n]+)\]", answer),
            "elapsed_ms": round((monotonic() - started) * 1000, 2),
            "steps": result.get("steps"),
            "tools": stored.get("tools", []),
            "context": _context_summary(stored.get("context_packet")),
            "task_note": stored.get("task_note"),
            "fault": case.fault,
            "model": profile.model or "deterministic",
        }
    except Exception as exc:
        return {
            "id": case.id, "trial": trial, "status": "failed", "checks": {},
            "error_type": type(exc).__name__, "error": str(exc)[:300],
            "elapsed_ms": round((monotonic() - started) * 1000, 2),
            "fault": case.fault, "model": profile.model or "deterministic",
        }


def _percentile(values, ratio):
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(len(ordered) * ratio) - 1)]


def _metrics(rows):
    evaluated = [row for row in rows if row["status"] != "skipped"]
    passed = [row for row in evaluated if row["status"] == "passed"]
    tools = [tool for row in evaluated for tool in row.get("tools", [])]
    context_drops = [
        len(item.get("dropped", []))
        for row in evaluated
        for item in (row.get("context") or {}).get("sections", {}).values()
    ]
    citations = [row for row in evaluated if row.get("citations")]
    latencies = [row["elapsed_ms"] for row in evaluated]
    return {
        "cases": len(rows), "evaluated": len(evaluated), "skipped": len(rows) - len(evaluated),
        "passed": len(passed), "pass_rate": len(passed) / len(evaluated) if evaluated else 0,
        "avg_elapsed_ms": round(mean(latencies), 2) if latencies else 0,
        "p95_elapsed_ms": _percentile(latencies, 0.95),
        "avg_steps": round(mean(row.get("steps") or 0 for row in evaluated), 2) if evaluated else 0,
        "tool_success_rate": (sum(tool["status"] != "failed" for tool in tools) / len(tools)) if tools else None,
        "citation_rate": len(citations) / len(evaluated) if evaluated else 0,
        "context_dropped_items": sum(context_drops),
    }


def render_markdown(report):
    lines = ["# Reflow Harness Report", "",
             f"- Suite: `{report['suite']}`",
             f"- Generated: `{report['generated_at']}`",
             f"- Trials: `{report.get('trials', 1)}`",
             f"- Code: `{report.get('provenance', {}).get('code_revision', '')}` "
             f"· dirty: `{report.get('provenance', {}).get('code_dirty', True)}`", "",
             "## Profiles", "",
             "| Profile | Model | Pass | Skipped | Pass rate | Avg ms | P95 ms | Tool success | Citations |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for profile in report["profiles"]:
        metric = profile["metrics"]
        tool_rate = "-" if metric["tool_success_rate"] is None else f"{metric['tool_success_rate']:.0%}"
        lines.append(
            f"| {profile['id']} | `{profile['model'] or 'deterministic'}` | "
            f"{metric['passed']}/{metric['evaluated']} | {metric['skipped']} | {metric['pass_rate']:.0%} | "
            f"{metric['avg_elapsed_ms']:.0f} | {metric['p95_elapsed_ms']:.0f} | "
            f"{tool_rate} | {metric['citation_rate']:.0%} |")
    if report.get("comparison"):
        lines.extend(["", "## Comparison", "", "| Profile | Pass delta | Latency delta |", "| --- | ---: | ---: |"])
        for item in report["comparison"]:
            lines.append(f"| {item['profile']} | {item['pass_rate_delta']:+.1%} | "
                         f"{item['avg_elapsed_ms_delta']:+.0f} ms |")
    failures = [(profile["id"], row) for profile in report["profiles"]
                for row in profile["cases"] if row["status"] == "failed"]
    lines.extend(["", "## Failures", ""])
    if failures:
        for profile, row in failures:
            detail = ", ".join(f"{name}={'pass' if ok else 'fail'}" for name, ok in row.get("checks", {}).items())
            error = f"{row.get('error_type', 'failed')}: {row.get('error', '')}".rstrip(": ")
            lines.append(f"- `{profile}/{row['id']}/t{row.get('trial', 1)}`：{detail or error}")
    else:
        lines.append("No failed cases.")
    return "\n".join(lines) + "\n"


def _provenance():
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
        "evals/harness_suites.json",
        "evals/cases.json",
        "evals/role_cases.json",
        "examples/cn-match.json",
        "evals/fixtures/cn-review-001.json",
    ]
    code_files = [
        "evals/harness.py",
        "src/lol_agent/features/review/service.py",
        "src/lol_agent/features/review/nodes.py",
        "src/lol_agent/features/review/analysis.py",
    ]

    def digest(relative):
        return hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()

    data_sha256 = {name: digest(name) for name in data_files if (ROOT / name).is_file()}
    kb_path = knowledge_json_path()
    data_sha256["knowledge.json"] = hashlib.sha256(kb_path.read_bytes()).hexdigest()
    return {
        "schema_version": 2,
        "code_revision": revision,
        "code_dirty": dirty,
        "python": sys.version.split()[0],
        "data_sha256": data_sha256,
        "source_sha256": {name: digest(name) for name in code_files if (ROOT / name).is_file()},
    }


def run_suite(name, profiles, *, base_env=None, work_root=None, service_factory=None, on_progress=None, trials=1):
    if trials < 1:
        raise ValueError("trials 至少为 1")
    suite = load_suite(name)
    base_env = dict(base_env if base_env is not None else Settings.load().environment)
    service_factory = service_factory or Service
    total = len(profiles) * len(suite["cases"]) * trials
    completed = 0
    with tempfile.TemporaryDirectory(prefix="reflow-harness-") as temporary:
        root = Path(work_root or temporary)
        if work_root:
            root = root / f"run-{uuid4().hex[:10]}"
            root.mkdir(parents=True, exist_ok=True)
        reports = []
        for profile in profiles:
            rows = []
            for case in suite["cases"]:
                for trial in range(1, trials + 1):
                    row = run_case(profile, case, root, base_env, service_factory, trial)
                    rows.append(row)
                    completed += 1
                    if on_progress is not None:
                        on_progress(completed, total, profile.id, case.id)
            reports.append({
                "id": profile.id, "model": profile.model,
                "metrics": _metrics(rows), "cases": rows,
            })
    comparison = []
    if reports:
        baseline = reports[0]["metrics"]
        comparison = [{
            "profile": profile["id"],
            "pass_rate_delta": profile["metrics"]["pass_rate"] - baseline["pass_rate"],
            "avg_elapsed_ms_delta": profile["metrics"]["avg_elapsed_ms"] - baseline["avg_elapsed_ms"],
        } for profile in reports[1:]]
    return {
        "version": 2, "suite": name, "description": suite["description"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "trials": trials, "provenance": _provenance(),
        "profiles": reports, "comparison": comparison,
    }


def _profiles(names, models, base_env):
    profiles = []
    for name in names:
        if name == "deterministic":
            profiles.append(Profile("deterministic", ""))
        elif name == "configured":
            model = base_env.get("LOL_MODEL") or base_env.get("LLM_MODEL") or ""
            if not model:
                raise ValueError("configured Profile 没有可用的 LOL_MODEL / LLM_MODEL")
            profiles.append(Profile("configured", model))
        else:
            raise ValueError(f"未知 Profile：{name}")
    existing = {profile.id for profile in profiles}
    for model in models:
        profile_id = f"model:{model}"
        if profile_id not in existing:
            profiles.append(Profile(profile_id, model))
            existing.add(profile_id)
    return profiles


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reflow Agent Harness")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list", help="列出套件")
    run = subparsers.add_parser("run", help="运行套件")
    run.add_argument("--suite", default="smoke")
    run.add_argument("--profiles", default="deterministic",
                     help="逗号分隔：deterministic、configured")
    run.add_argument("--models", default="", help="额外模型名，逗号分隔")
    run.add_argument("--trials", type=int, default=1, help="每个用例的重复次数")
    run.add_argument("--report", type=Path)
    run.add_argument("--markdown", type=Path)
    run.add_argument("--work-root", type=Path)
    run.add_argument("--fail-on-error", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "run" and args.trials < 1:
        parser.error("--trials 至少为 1")

    if args.command == "list":
        print(json.dumps(list_suites(), ensure_ascii=False, indent=2))
        return 0

    base_env = dict(Settings.load().environment)
    profiles = _profiles(
        [name.strip() for name in args.profiles.split(",") if name.strip()],
        [name.strip() for name in args.models.split(",") if name.strip()],
        base_env,
    )
    report = run_suite(
        args.suite, profiles, base_env=base_env, work_root=args.work_root, trials=args.trials
    )
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(render_markdown(report), "utf-8")
    print(render_markdown(report))
    if args.fail_on_error and any(row["status"] == "failed"
                                  for profile in report["profiles"] for row in profile["cases"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
