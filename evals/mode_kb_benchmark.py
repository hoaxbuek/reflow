"""Deterministic benchmark for mode knowledge-base routing and isolation."""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from lol_agent.domain.review import GameEvent, GoldPoint, Match, MatchParticipant, PlayerPerformance
from lol_agent.features.review.citations import grounded_quantities
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.tools.registry import review_tools

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "evals" / "mode_kb_cases.json"
DEFAULT_BASELINE = ROOT / "evals" / "mode_kb_baseline.json"
NAMED_LIBS = ("ranked", "normal", "aram", "aram_mayhem")


def _sample_match(meta: dict) -> Match:
    return Match(
        match_id=f"KB-{meta.get('queue_id') or 'none'}",
        server="HN1", patch="16.24",
        queue_id=meta.get("queue_id"), game_mode=meta.get("game_mode"),
        map_id=meta.get("map_id"), game_type=meta.get("game_type"),
        player_id=1, comparison_id=6 if meta.get("queue_id") in (400, 420, 440, 490) else None,
        player_position="UTILITY" if meta.get("queue_id") in (400, 420, 440, 490) else None,
        participants=[MatchParticipant(participant_id=1, team_id=100, champion_id=103),
                      MatchParticipant(participant_id=2, team_id=100, champion_id=22),
                      MatchParticipant(participant_id=6, team_id=200, champion_id=157)],
        frames=[
            {"minute": 10, "player_gold": 5000, "opponent_gold": 5300, "level": 9,
             "lane_cs": 20, "jungle_cs": 0, "timestamp_ms": 600_000},
            {"minute": 15, "player_gold": 8200, "opponent_gold": 8400, "level": 11,
             "lane_cs": 31, "jungle_cs": 0, "timestamp_ms": 900_000},
        ],
        gold_points=[GoldPoint(timestamp_ms=600_000, team_delta=-800),
                     GoldPoint(timestamp_ms=900_000, team_delta=400),
                     GoldPoint(timestamp_ms=1_200_000, team_delta=-300)],
        key_events=[
            GameEvent(timestamp_ms=60_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=130_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=310_000, kind="CHAMPION_KILL", killer_id=1, victim_id=6, assisting_ids=[2]),
            GameEvent(timestamp_ms=920_000, kind="BUILDING_KILL", team_id=100, target="TOWER"),
            GameEvent(timestamp_ms=1_000_000, kind="ELITE_MONSTER_KILL", team_id=100, target="DRAGON"),
        ],
        player_performance=PlayerPerformance(gold_earned=11000, damage_to_champions=18000,
                                             damage_taken=9000, vision_score=45),
    )


def _provenance(cases_path: Path) -> dict:
    try:
        revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet"], check=False).returncode != 0
    except (OSError, subprocess.SubprocessError):
        revision, dirty = "", True
    files = [
        "src/lol_agent/rag/retrieval.py",
        "src/lol_agent/rag/relevance.py",
        "src/lol_agent/tools/registry.py",
        "src/lol_agent/domain/game_mode.py",
        "src/lol_agent/domain/knowledge_base.py",
        "evals/build_mode_knowledge.py",
        "evals/build_mode_kb_cases.py",
        "evals/mode_kb_benchmark.py",
    ]
    source_sha256 = {rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
                     for rel in files if (ROOT / rel).is_file()}
    source_sha256["knowledge.json"] = hashlib.sha256(knowledge_json_path().read_bytes()).hexdigest()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_revision": revision, "code_dirty": dirty,
        "python": sys.version.split()[0],
        "cases_sha256": hashlib.sha256(Path(cases_path).read_bytes()).hexdigest(),
        "source_sha256": source_sha256,
    }


def run_benchmark(
    cases_path: Path = DEFAULT_CASES, k: int | None = None, embeddings=None, profile_name: str = "keyword-deterministic"
) -> dict:
    payload = json.loads(Path(cases_path).read_text("utf-8"))
    top_k = k or payload.get("k", 3)
    notes = load_review_notes(None)
    rows = []

    for case in payload["cases"]:
        match = _sample_match(case["match"]) if case.get("match") is not None else None
        tools = review_tools(match, notes, embeddings)
        res = tools.invoke("search_notes", {"query": case["question"]})
        retrieval = res.get("retrieval") or {}
        hits = res.get("hits") or []
        hit_ids = [h["id"] for h in hits]
        relevant = case.get("relevant") or []

        route_ok = retrieval.get("knowledge_base") == case["expected_kb"]
        violations = []
        forbid_prefixes = tuple(case.get("forbid_hit_prefixes") or ())
        lib = case.get("library")
        for hit in hits:
            modes = hit.get("modes") or []
            if case.get("general") and hit["id"].startswith("mode/"):
                violations.append({"id": hit["id"], "reason": "mode_note_in_general_pool"})
            if lib and lib not in modes:
                violations.append({"id": hit["id"], "reason": f"hit not member of {lib}"})
            if forbid_prefixes and hit["id"].startswith(forbid_prefixes):
                violations.append({"id": hit["id"], "reason": f"forbidden prefix in {forbid_prefixes}"})

        expect_code = case.get("expect_code")
        if expect_code:
            boundary_ok = (res.get("code") == expect_code and not hits
                           and bool((res.get("context") or {}).get("source")))
        else:
            boundary_ok = res.get("code") not in {"mode_library_unavailable"}

        context = res.get("context") or {}
        context_present = bool(context.get("source") and context.get("text"))
        context_ok = (
            grounded_quantities(context["text"], {context["source"]: context["text"]}, [context["source"]])
            if context_present else True
        )

        first_relevant_rank = next((i for i, hid in enumerate(hit_ids, start=1) if hid in relevant), None)
        strict_pass = route_ok and not violations and boundary_ok and context_ok and (
            bool(first_relevant_rank and first_relevant_rank <= top_k) if relevant else True
        )

        native_prefix = f"mode/{lib}/" if lib in NAMED_LIBS else ""
        native_count = sum(1 for hid in hit_ids if native_prefix and hid.startswith(native_prefix))
        rows.append({
            "id": case["id"], "group": case["split_group"], "library": lib,
            "question": case["question"], "expected_kb": case["expected_kb"],
            "actual_kb": retrieval.get("knowledge_base"), "policy": retrieval.get("library_policy"),
            "code": res.get("code"), "hit_ids": hit_ids, "expected_relevant": relevant,
            "route_ok": route_ok, "violations": violations, "boundary_ok": boundary_ok,
            "context_grounded_ok": context_ok, "first_relevant_rank": first_relevant_rank,
            "strict_pass": strict_pass, "native_hit_count": native_count, "hit_count": len(hit_ids),
            "context_present": context_present,
            "reason": res.get("error") or res.get("message") or "",
        })

    library_rows = [r for r in rows if r["group"] == "library"]
    trap_rows = [r for r in rows if r["group"] == "trap"]
    by_lib = {}
    for lib in NAMED_LIBS:
        sub = [r for r in library_rows if r["library"] == lib]
        mrr = sum(1.0 / r["first_relevant_rank"] for r in sub if r["first_relevant_rank"]) / len(sub)
        by_lib[lib] = {
            "cases": len(sub),
            "hit_rate": round(sum(r["hit_count"] > 0 for r in sub) / len(sub), 4),
            "recall_at_1": round(sum(r["first_relevant_rank"] == 1 for r in sub) / len(sub), 4),
            "recall_at_k": round(
                sum(bool(r["first_relevant_rank"] and r["first_relevant_rank"] <= top_k) for r in sub) / len(sub), 4
            ),
            "recall_at_5": round(
                sum(bool(r["first_relevant_rank"] and r["first_relevant_rank"] <= 5) for r in sub) / len(sub), 4
            ),
            "mrr": round(mrr, 4),
            "mean_native_hit_share": round(
                sum(r["native_hit_count"] / r["hit_count"] for r in sub if r["hit_count"])
                / max(1, sum(r["hit_count"] > 0 for r in sub)),
                4,
            ),
            "zero_leak_rate": round(sum(not r["violations"] for r in sub) / len(sub), 4),
        }

    total_lib = len(library_rows)
    metrics = {
        "cases": len(rows),
        "library_cases": total_lib,
        "trap_cases": len(trap_rows),
        "k": top_k,
        "route_accuracy": round(sum(r["route_ok"] for r in rows) / len(rows), 4),
        "cross_library_violation_hits": sum(len(r["violations"]) for r in rows),
        "cases_with_leak": sum(bool(r["violations"]) for r in rows),
        "cross_library_leak_case_rate": round(sum(bool(r["violations"]) for r in rows) / len(rows), 4),
        "context_cases": sum(r["context_present"] for r in rows),
        "context_grounded_rate": round(
            sum(r["context_grounded_ok"] for r in rows if r["context_present"])
            / max(1, sum(r["context_present"] for r in rows)),
            4,
        ),
        "trap_pass_rate": round(sum(r["strict_pass"] for r in trap_rows) / len(trap_rows), 4),
        "library_recall_at_k": round(
            sum(bool(r["first_relevant_rank"] and r["first_relevant_rank"] <= top_k) for r in library_rows) / total_lib,
            4,
        ),
        "library_recall_at_1": round(sum(r["first_relevant_rank"] == 1 for r in library_rows) / total_lib, 4),
        "library_mrr": round(
            sum(1.0 / r["first_relevant_rank"] for r in library_rows if r["first_relevant_rank"]) / total_lib, 4
        ),
        "strict_case_pass_rate": round(sum(r["strict_pass"] for r in rows) / len(rows), 4),
    }
    return {
        "version": 1,
        "cases_file": str(Path(cases_path).relative_to(ROOT))
        if Path(cases_path).is_relative_to(ROOT)
        else str(cases_path),
        "scope": payload["scope"],
        "retrieval_profile": profile_name,
        "provenance": _provenance(Path(cases_path)),
        "metrics": metrics,
        "by_library": by_lib,
        "failed_rows": [r for r in rows if not r["strict_pass"]],
        "rows": rows,
    }


def check_baseline(report: dict, baseline_path: Path = DEFAULT_BASELINE) -> list[str]:
    baseline = json.loads(Path(baseline_path).read_text("utf-8"))
    failures = []
    for key, minimum in baseline.get("minimums", {}).items():
        actual = report["metrics"][key]
        if actual < minimum:
            failures.append(f"{key}: {actual} < minimum {minimum}")
    for key, maximum in baseline.get("maximums", {}).items():
        actual = report["metrics"][key]
        if actual > maximum:
            failures.append(f"{key}: {actual} > maximum {maximum}")
    return failures


def render_markdown(report: dict) -> str:
    m = report["metrics"]
    lines = [
        "# 分模式知识库路由与隔离基准",
        "",
        f"- 范围：{report['scope']}",
        f"- 检索 profile：`{report.get('retrieval_profile', 'keyword-deterministic')}`",
        f"- 生成时间：`{report['provenance']['generated_at']}`",
        f"- 代码：`{report['provenance']['code_revision'] or 'no-git'}` · dirty: "
        f"`{report['provenance']['code_dirty']}`",
        "",
        "## 总体指标",
        "",
        f"- 路由准确率：`{m['route_accuracy']:.4f}`（目标库与实际检索库一致）",
        f"- 跨库违规命中数：**{m['cross_library_violation_hits']}**；出现串库的用例数：**{m['cases_with_leak']}** "
        f"/ {m['cases']}",
        f"- 模式指标上下文数值自洽率：`{m['context_grounded_rate']:.4f}`",
        f"- {m['trap_cases']} 条陷阱题通过率：`{m['trap_pass_rate']:.4f}`",
        f"- {m['library_cases']} 条四库检索 Recall@1：`{m['library_recall_at_1']:.4f}` · Recall@{m['k']}："
        f"`{m['library_recall_at_k']:.4f}` · MRR：`{m['library_mrr']:.4f}`",
        "",
        "## 各知识库检索表现",
        "",
        "| 知识库 | 用例 | 有结果率 | Recall@1 | Recall@k | Recall@5 | MRR | 原生笔记平均占比 | 零串库率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for lib in NAMED_LIBS:
        b = report["by_library"][lib]
        lines.append(
            f"| `{lib}` | {b['cases']} | {b['hit_rate']:.3f} | {b['recall_at_1']:.3f} | {b['recall_at_k']:.3f} "
            f"| {b['recall_at_5']:.3f} | {b['mrr']:.3f} | "
            f"{b['mean_native_hit_share']:.3f} | {b['zero_leak_rate']:.3f} |"
        )
    lines.extend(["", "## 未通过用例（如有则保留）", ""])
    if not report["failed_rows"]:
        lines.append("无未通过用例。")
    else:
        lines.extend(["| 用例 | 目标库 | 实际库 | 原因/命中 |", "| --- | --- | --- | --- |"])
        for r in report["failed_rows"]:
            detail = r["reason"] or ("、".join(r["hit_ids"])[:160]) or ("违规：" + str(r["violations"]))
            lines.append(f"| {r['id']} | {r['expected_kb']} | {r['actual_kb']} | {detail.replace('|', '/')} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Mode knowledge base routing and isolation benchmark")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--k", type=int)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--fail-on-baseline", action="store_true")
    parser.add_argument(
        "--vectors",
        action="store_true",
        help="Enable embedding hybrid retrieval on top of mode-filtered pools (uses local vector model).",
    )
    args = parser.parse_args()
    suffix = "-hybrid" if args.vectors else ""
    if args.report is None:
        stem = "mode_kb_heldout_report" if "heldout" in args.cases.stem else "mode_kb_report"
        args.report = ROOT / f"evals/{stem}{suffix}.json"
    if args.markdown is None:
        args.markdown = args.report.with_suffix(".md")

    if args.vectors:
        import tempfile
        from dataclasses import replace
        from lol_agent.core.config import Settings
        from lol_agent.llm.provider import embedding_provider
        from lol_agent.rag.vector_cache import cache_embeddings

        base = Settings.load()
        if not base.embedding_model.strip():
            base = replace(base, embedding_model="fastembed:BAAI/bge-small-zh-v1.5")
        provider = embedding_provider(base)
        with tempfile.TemporaryDirectory(prefix="mode-kb-vec-cache-") as tmp:
            settings = replace(base, data_dir=Path(tmp))
            emb = cache_embeddings(provider, settings)
            report = run_benchmark(
                args.cases, args.k, embeddings=emb, profile_name=f"hybrid-vector:{base.embedding_model}"
            )
    else:
        report = run_benchmark(args.cases, args.k)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.write_text(render_markdown(report), "utf-8")
    print(render_markdown(report))
    if args.fail_on_baseline and not args.vectors and args.baseline.is_file():
        failures = check_baseline(report, args.baseline)
        if failures:
            print("BASELINE FAILURES:", failures)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
