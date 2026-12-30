"""Online model acceptance for mode knowledge-base routing (small-sample smoke).

Uses one identical question and plan across five synthetic match inputs (four named
knowledge bases plus one restricted mode). Synthetic match inputs are clearly labeled
and never presented as real player match history.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from lol_agent.core.config import Settings
from lol_agent.domain.review import GameEvent, GoldPoint, Match, MatchParticipant, PlayerPerformance, Review
from lol_agent.features.review.service import Service
from lol_agent.rag.data_paths import knowledge_json_path

ROOT = Path(__file__).resolve().parents[1]

SCENARIOS = [
    {
        "id": "ranked", "label": "排位（420 单双排）", "expected_kb": "mode/ranked",
        "match": {"queue_id": 420, "game_mode": "CLASSIC", "map_id": 11, "game_type": "MATCHED_GAME"},
        "position": "MIDDLE",
    },
    {
        "id": "normal", "label": "普通匹配（400 普通征召）", "expected_kb": "mode/normal",
        "match": {"queue_id": 400, "game_mode": "CLASSIC", "map_id": 11, "game_type": "MATCHED_GAME"},
        "position": None,
    },
    {
        "id": "aram", "label": "经典大乱斗（450 极地大乱斗）", "expected_kb": "mode/aram",
        "match": {"queue_id": 450, "game_mode": "ARAM", "map_id": 12, "game_type": "MATCHED_GAME"},
        "position": None,
    },
    {
        "id": "aram_mayhem", "label": "海克斯大乱斗（2400 ARAM: Mayhem）", "expected_kb": "mode/aram_mayhem",
        "match": {"queue_id": 2400, "game_mode": "KIWI", "map_id": 12, "game_type": "MATCHED_GAME"},
        "position": None,
    },
    {
        "id": "special_urf", "label": "特殊模式（900 无限乱斗，无专属库）", "expected_kb": None,
        "match": {"queue_id": 900, "game_mode": "URF", "map_id": 11, "game_type": "MATCHED_GAME"},
        "position": None,
    },
]
QUESTION = "这局我的经济、伤害和阵亡交换怎么复盘，下一步最该练什么？"


def _match(spec: dict) -> Match:
    m = spec["match"]
    return Match(
        match_id=f"SYNTH-{m['queue_id']}-MODE-EVAL",
        server="HN1",
        patch="16.24",
        queue_id=m["queue_id"],
        game_mode=m["game_mode"],
        map_id=m["map_id"],
        game_type=m["game_type"],
        player_id=1,
        comparison_id=6 if spec["position"] else None,
        player_position=spec["position"],
        participants=[
            MatchParticipant(participant_id=1, team_id=100, champion_id=103),
            MatchParticipant(participant_id=2, team_id=100, champion_id=22),
            MatchParticipant(participant_id=6, team_id=200, champion_id=157),
        ],
        frames=[
            {
                "minute": 10,
                "player_gold": 5200,
                "opponent_gold": 5600,
                "level": 9,
                "lane_cs": 62,
                "jungle_cs": 0,
                "current_gold": 640,
                "timestamp_ms": 600_000,
            },
            {
                "minute": 15,
                "player_gold": 8100,
                "opponent_gold": 8600,
                "level": 11,
                "lane_cs": 98,
                "jungle_cs": 0,
                "current_gold": 420,
                "timestamp_ms": 900_000,
            },
        ],
        gold_points=[
            GoldPoint(timestamp_ms=300_000, team_delta=200),
            GoldPoint(timestamp_ms=600_000, team_delta=-900),
            GoldPoint(timestamp_ms=900_000, team_delta=-400),
        ],
        key_events=[
            GameEvent(timestamp_ms=420_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=540_000, kind="CHAMPION_KILL", killer_id=1, victim_id=6),
            GameEvent(timestamp_ms=610_000, kind="CHAMPION_KILL", killer_id=6, victim_id=1),
            GameEvent(timestamp_ms=880_000, kind="BUILDING_KILL", team_id=200, target="TOWER"),
        ],
        player_performance=PlayerPerformance(
            gold_earned=12500, damage_to_champions=16800, damage_taken=11200, vision_score=28
        ),
    )


def _provenance() -> dict:
    try:
        revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet"], check=False).returncode != 0
    except (OSError, subprocess.SubprocessError):
        revision, dirty = "", True
    files = [
        "src/lol_agent/rag/retrieval.py",
        "src/lol_agent/tools/registry.py",
        "src/lol_agent/domain/game_mode.py",
        "src/lol_agent/domain/knowledge_base.py",
        "src/lol_agent/features/review/analysis.py",
        "src/lol_agent/features/review/nodes.py",
        "evals/mode_model_acceptance.py",
    ]
    source_sha256 = {rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() for rel in files}
    source_sha256["knowledge.json"] = hashlib.sha256(knowledge_json_path().read_bytes()).hexdigest()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_revision": revision, "code_dirty": dirty, "python": sys.version.split()[0],
        "source_sha256": source_sha256,
    }


class _EventCapture(__import__("logging").Handler):
    def __init__(self):
        super().__init__(level=__import__("logging").INFO)
        self.records: list[dict] = []

    def emit(self, record):
        msg = record.getMessage()
        try:
            obj = json.loads(msg)
        except Exception:
            return
        if isinstance(obj, dict) and obj.get("event") in {
            "interpretation_fallback", "interpretation_too_long", "invalid_citation", "unsupported_quantity",
            "interpretation_invalid_schema",
            "context_packet", "tool_error", "tool",
        }:
            self.records.append(obj)


def run_acceptance(limit: int | None = None) -> dict:
    import logging

    base_settings = Settings.load()
    from lol_agent.rag.retrieval import load_notes
    note_modes_list = {n.id: n.modes for n in load_notes(knowledge_json_path())}

    capture = _EventCapture()
    logger = logging.getLogger("lol_agent")
    logger.addHandler(capture)
    logger.setLevel(logging.INFO)
    scenarios = SCENARIOS[:limit] if limit else SCENARIOS

    results = []
    with tempfile.TemporaryDirectory(prefix="reflow-mode-model-") as tmp:
        settings = replace(base_settings, data_dir=Path(tmp), memory_backend="sqlite", embedding_model="")
        service = Service(settings)
        try:
            for index, spec in enumerate(scenarios, start=1):
                print(f"[{index}/{len(SCENARIOS)}] running {spec['label']} ...", flush=True)
                match = _match(spec)
                capture.records.clear()
                started = time.perf_counter()
                res = service.run(
                    "mode-model-acceptance", f"s-{spec['id']}",
                    Review(question=QUESTION, minute=10, match=match), on_token=lambda _text: None,
                )
                wall_s = round(time.perf_counter() - started, 2)
                search_ev = next((e for e in res["evidence"] if e["tool"] == "search_notes"), {})
                retrieval = search_ev.get("retrieval") or {}
                actual_kb = retrieval.get("knowledge_base")
                hit_ids = {h["id"] for h in search_ev.get("hits", [])}
                hit_modes = {h["id"]: h.get("modes") or [] for h in search_ev.get("hits", [])}
                cited_ids = [c["id"] for c in res["citations"]]
                context_source = (search_ev.get("context") or {}).get("source")

                cited_note_ids = [cid for cid in cited_ids if cid in hit_ids]
                foreign_cited = []
                if spec["expected_kb"] is None:
                    foreign_cited = list(cited_note_ids)
                else:
                    expected_lib = spec["expected_kb"].split("/")[1]
                    foreign_cited = [
                        cid for cid in cited_note_ids
                        if expected_lib not in (note_modes_list.get(cid) or hit_modes.get(cid) or [])
                    ]

                answer = res["answer"]
                fallback = answer.startswith("模型本轮未产出可验证的分析结论")
                model_answer = bool(answer.strip()) and not fallback
                checks = {
                    "route_ok": actual_kb == spec["expected_kb"],
                    "model_answer_produced": model_answer,
                    "no_foreign_cited_notes": not foreign_cited,
                    "restricted_boundary_ok": (spec["expected_kb"] is not None) or (
                        not cited_note_ids and context_source in cited_ids
                    ),
                }
                signals = {
                    "mentions_augment_unverified": (
                        "强化" in answer and any(w in answer for w in ("未核对", "未读取", "未确认", "回放"))
                    ),
                    "explicitly_states_library_boundary": any(w in answer for w in ("专属知识库", "知识库", "模式"))
                    or spec["expected_kb"] is None,
                }
                results.append(
                    {
                        "id": spec["id"],
                        "label": spec["label"],
                        "queue_id": match.queue_id,
                        "question": QUESTION,
                        "plan": None,
                        "tools_used": [e["tool"] for e in res["evidence"]],
                        "expected_kb": spec["expected_kb"],
                        "actual_kb": actual_kb,
                        "knowledge_base_label": retrieval.get("knowledge_base_label"),
                        "retrieved_hit_ids": sorted(hit_ids),
                        "cited_note_ids": cited_note_ids,
                        "context_cited": context_source in cited_ids,
                        "foreign_cited_notes": foreign_cited,
                        "model_answer_produced": model_answer,
                        "fallback_used": fallback,
                        "elapsed_seconds": wall_s,
                        "model_usage": res.get("model_usage"),
                        "checks": checks,
                        "passed": all(checks.values()),
                        "signals": signals,
                        "validation_events": [
                            {
                                k: v
                                for k, v in ev.items()
                                if k
                                in (
                                    "event",
                                    "error_type",
                                    "characters",
                                    "attempt",
                                    "skip_reason",
                                    "name",
                                    "status",
                                    "code",
                                    "facts",
                                )
                            }
                            for ev in capture.records
                            if ev.get("event") != "context_packet"
                        ],
                        "answer": answer,
                        "citations": [
                            {"id": c["id"], "title": c.get("title"), "text": c.get("text", "")[:200]}
                            for c in res["citations"]
                        ],
                    }
                )
                print(
                    f"    passed={all(checks.values())}, model_answer={model_answer}, wall={wall_s}s, "
                    f"cited={cited_ids}",
                    flush=True,
                )
        finally:
            service.close()

    summary = {
        "runs": len(results),
        "passed": sum(r["passed"] for r in results),
        "pass_rate": round(sum(r["passed"] for r in results) / len(results), 4),
        "model_answers_produced": sum(r["model_answer_produced"] for r in results),
        "route_ok_count": sum(r["checks"]["route_ok"] for r in results),
        "foreign_cited_note_total": sum(len(r["foreign_cited_notes"]) for r in results),
        "distinct_cited_note_sets": len({tuple(sorted(r["cited_note_ids"])) for r in results}),
        "distinct_answers": len({r["answer"] for r in results}),
    }
    return {
        "version": 1,
        "scope": (
            "在线模型跨模式冒烟：5 个合成构造对局输入（4 个专属知识库模式 + 1 个受限特殊模式）× 同一问题 × plan=None "
            "自然规划 × 1 次真实模型运行（采用与网页一致的 on_token 流式生产路径，流式校验失败仅对通过校验稿发 "
            "token），检索采用 keyword profile（显式关闭本机未缓存的 fastembed 向量模型，避免离线 DNS "
            "下载失败干扰工具执行；首轮向量尝试卡下载失败的报告另存为 *-embed-download-stall.*）。"
            "合成输入仅用于受控跨模式对比，不是真实玩家战绩，样本量不足以做模型排名。"
        ),
        "input_type": "synthetic-controlled-match-input",
        "model": base_settings.model,
        "provenance": _provenance(),
        "summary": summary,
        "results": results,
    }


def render_markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# 跨模式知识库在线模型冒烟报告",
        "",
        f"- 范围：{report['scope']}",
        f"- 模型：`{report['model']}` · 生成时间：`{report['provenance']['generated_at']}`",
        "",
        "说明：`validation_events` 保留模型草稿在引用/数值校验中被拦截的真实原因。",
        f"- 通过：**{s['passed']}/{s['runs']}** · 产出非兜底模型回答："
        f"**{s['model_answers_produced']}/{s['runs']}** · 路由正确：**{s['route_ok_count']}/{s['runs']}** · "
        f"跨库引用笔记数：**{s['foreign_cited_note_total']}**",
        f"- 不同引用笔记组合数：`{s['distinct_cited_note_sets']}`，不同回答数：`{s['distinct_answers']}`（共 "
        f"{s['runs']} 次运行）",
        "",
        "| 场景 | 目标库 | 实际知识库 | 模型非兜底回答 | 跨库引用 | 强化未核信号 | 耗时(s) | 通过 |",
        "| --- | --- | --- | --- | ---: | --- | ---: | --- |",
    ]
    for r in report["results"]:
        lines.append(
            f"| {r['label']} | `{r['expected_kb'] or '-'}` | `{r['actual_kb'] or '-'}` | {r['model_answer_produced']} "
            f"| {len(r['foreign_cited_notes'])} | {r['signals']['mentions_augment_unverified']} | "
            f"{r['elapsed_seconds']} | {r['passed']} |"
        )
    for r in report["results"]:
        lines.extend([
            "", f"## {r['label']}", "",
            f"- 问题：`{r['question']}`",
            f"- 校验事件：`{json.dumps(r['validation_events'], ensure_ascii=False)}`",
            f"- 知识库标签：`{r['knowledge_base_label']}` · 引用笔记：`{', '.join(r['cited_note_ids']) or '无'}`",
            "", r["answer"], "",
        ])
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Online cross-mode model smoke")
    parser.add_argument("--report", type=Path, default=ROOT / "evals" / "mode_model_report.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "evals" / "mode_model_report.md")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--require-all", action="store_true")
    args = parser.parse_args()
    report = run_acceptance(limit=args.limit)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    args.markdown.write_text(render_markdown(report), "utf-8")
    print(render_markdown(report))
    return 0 if (not args.require_all or report["summary"]["passed"] == report["summary"]["runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
