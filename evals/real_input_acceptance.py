import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError, connect, review_match
from lol_agent.data_sources.cn.timeline import _review_match_from, load_review_match
from lol_agent.data_sources.cn.timeline_cache import read_timeline
from lol_agent.domain.review import Review
from lol_agent.features.replay.models import ReplayFileInput
from lol_agent.features.replay.service import analyze_replay_file
from lol_agent.features.review.service import Service

ROOT = Path(__file__).resolve().parents[1]


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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
    sources = [
        "evals/real_input_acceptance.py",
        "src/lol_agent/data_sources/cn/lcu.py",
        "src/lol_agent/data_sources/cn/timeline.py",
        "src/lol_agent/data_sources/cn/timeline_cache.py",
        "src/lol_agent/features/replay/service.py",
        "src/lol_agent/features/review/service.py",
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_revision": revision,
        "code_dirty": dirty,
        "python": sys.version.split()[0],
        "source_sha256": {name: _sha256(ROOT / name) for name in sources},
    }


def _match_report(match, raw_frames):
    limitations = []
    if len(match.participants) < 10:
        limitations.append("roster_incomplete")
    if match.comparison_id is None:
        limitations.append("opponent_unresolved")
    if match.lane_gold(10) is None:
        limitations.append("no_lane_gold_at_10m")
    if len(match.frames) < len(raw_frames):
        limitations.append("frames_without_required_player_gold")
    return {
        "game_id": match.match_id,
        "server": match.server,
        "patch": match.patch,
        "status": "parsed",
        "raw_frames": len(raw_frames),
        "normalized_frames": len(match.frames),
        "gold_points": len(match.gold_points),
        "key_events": len(match.key_events),
        "participants": len(match.participants),
        "player_position": match.player_position,
        "opponent_id": match.comparison_id,
        "lane_gold_at_10m": match.lane_gold(10),
        "limitations": limitations,
    }


def _cached_review(match, work_dir):
    if match is None:
        return {"status": "skipped", "reason": "no_match_with_lane_gold_at_10m"}
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(work_dir),
        "LOL_MODEL": "",
        "LLM_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
        "LOL_MEMORY_BACKEND": "sqlite",
    })
    service = Service(settings)
    try:
        result = service.run(
            "real-input-acceptance",
            "cached-review",
            Review(
                question="10 分钟对位经济差多少？",
                minute=10,
                plan=["lane_gold"],
                match=match,
            ),
        )
    finally:
        service.close()
    expected = f"{match.lane_gold(10):+d}"
    source = f"{match.match_id}@10m"
    passed = expected in result["answer"] and source in result["answer"]
    return {
        "status": "passed" if passed else "failed",
        "mode": "deterministic",
        "match_id": match.match_id,
        "expected_delta": match.lane_gold(10),
        "answer": result["answer"],
        "citation_ids": [item["id"] for item in result.get("citations", [])],
    }


def evaluate_cache(cache_path, work_dir):
    cache_path = Path(cache_path).resolve()
    before = _sha256(cache_path)
    uri = f"file:{cache_path.as_posix()}?mode=ro"
    rows = []
    matches = {}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        game_rows = db.execute(
            "SELECT owner, game_id FROM timeline_games ORDER BY game_id DESC"
        ).fetchall()
        for owner, game_id in game_rows:
            try:
                cached = read_timeline(db, owner, game_id)
                if not cached:
                    raise ClientError("缓存元数据或时间线为空")
                metadata, frames = cached
                match = _review_match_from(metadata, frames)
                matches[str(game_id)] = match
                rows.append(_match_report(match, frames))
            except Exception as exc:
                rows.append({
                    "game_id": str(game_id),
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })
    after = _sha256(cache_path)
    candidates = [
        match for match in matches.values()
        if match.comparison_id is not None and match.lane_gold(10) is not None
    ]
    review = _cached_review(candidates[0] if candidates else None, work_dir)
    parsed = [row for row in rows if row["status"] == "parsed"]
    report = {
        "input": {
            "path": str(cache_path),
            "sha256_before": before,
            "sha256_after": after,
            "unchanged": before == after,
            "access": "sqlite-read-only",
        },
        "summary": {
            "games": len(rows),
            "parsed": len(parsed),
            "failed": len(rows) - len(parsed),
            "automatic_opponents": sum(row["opponent_id"] is not None for row in parsed),
            "incomplete_rosters": sum("roster_incomplete" in row["limitations"] for row in parsed),
            "raw_frames": sum(row["raw_frames"] for row in parsed),
            "normalized_frames": sum(row["normalized_frames"] for row in parsed),
            "key_events": sum(row["key_events"] for row in parsed),
        },
        "review": review,
        "matches": rows,
    }
    return report, matches


def probe_live(limit=3, connector=connect):
    try:
        with connector(None) as client:
            account = client.account()
            history = client.history(limit, puuid=account)
            result = {
                "status": "passed",
                "connected": True,
                "account_confirmed": True,
                "history_count": len(history),
                "history": history,
            }
            match = None
            if history:
                game_id = history[0]["game_id"]
                game, player, frames = client.timeline(game_id, account)
                match = review_match(game, player, frames, None, True)
                result["latest"] = _match_report(match, frames)
            return result, match
    except ClientError as exc:
        return {
            "status": "unavailable",
            "connected": False,
            "error": str(exc),
        }, None


def evaluate_rofl(path, matches, live_match=None, match_loader=None):
    if path is None:
        return {"status": "not_requested"}
    path = Path(path).resolve()
    try:
        replay = ReplayFileInput(filename=path.name)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    result = {
        "filename": path.name,
        "game_id": replay.game_id,
        "platform": replay.platform,
        "exists": path.is_file(),
        "content_use": "local-sha256-only",
    }
    if not path.is_file():
        return {**result, "status": "failed", "error": "回放文件不存在"}
    result["sha256"] = _sha256(path)
    result["size_bytes"] = path.stat().st_size
    match = matches.get(replay.game_id)
    if match is None and live_match is not None and live_match.match_id == replay.game_id:
        match = live_match
    loader_error = None
    if match is None and match_loader is not None:
        try:
            match = match_loader(replay.game_id)
        except ClientError as exc:
            loader_error = str(exc)
    if match is None or match.match_id != replay.game_id:
        return {
            **result,
            "status": "blocked",
            "reason": loader_error or "对应时间线不在只读缓存中，且当前没有该局的在线 LCU 输入",
        }
    if match.server.casefold() != replay.platform.casefold():
        return {**result, "status": "failed", "error": "回放大区与时间线大区不一致"}
    analysis = analyze_replay_file(match)
    return {
        **result,
        "status": "passed",
        "analysis": analysis,
        "minute_count": analysis["minute_count"],
        "event_counts": analysis["event_counts"],
    }


def run_acceptance(cache_path, work_dir, rofl_path=None, live_limit=3):
    cache, matches = evaluate_cache(cache_path, work_dir)
    live, live_match = probe_live(live_limit)
    match_loader = None
    if live["status"] == "passed":
        settings = Settings.from_env({
            "LOL_DATA_DIR": str(Path(work_dir) / "rofl-cache"),
            "LOL_MODEL": "",
            "LLM_MODEL": "",
            "LOL_EMBEDDING_MODEL": "",
            "LOL_MEMORY_BACKEND": "sqlite",
        })
        match_loader = lambda game_id: load_review_match(
            settings, "real-input-acceptance", game_id=game_id
        )
    rofl = evaluate_rofl(rofl_path, matches, live_match, match_loader)
    cache_ok = cache["summary"]["failed"] == 0 and cache["input"]["unchanged"]
    review_ok = cache["review"]["status"] in {"passed", "skipped"}
    status = "passed" if (
        cache_ok and review_ok and live["status"] == "passed"
        and rofl["status"] in {"passed", "not_requested"}
    ) else "partial" if cache_ok and review_ok else "failed"
    return {
        "version": 1,
        "status": status,
        "provenance": _provenance(),
        "cache": cache,
        "live_lcu": live,
        "rofl": rofl,
    }


def render_markdown(report):
    cache = report["cache"]
    summary = cache["summary"]
    lines = [
        "# Reflow 真实外部输入验收",
        "",
        f"- 总结状态：`{report['status']}`（partial 不代表在线链路通过）",
        f"- 生成时间：`{report['provenance']['generated_at']}`",
        f"- 代码：`{report['provenance']['code_revision']}` · dirty: `{report['provenance']['code_dirty']}`",
        f"- 缓存：`{summary['parsed']}/{summary['games']}` 局解析成功，"
        f"原始帧 {summary['raw_frames']}，规范化帧 {summary['normalized_frames']}，事件 {summary['key_events']}",
        f"- 缓存只读校验：`{cache['input']['unchanged']}`",
        f"- 自动对位：{summary['automatic_opponents']} 局；不完整阵容：{summary['incomplete_rosters']} 局",
        f"- 缓存复盘：`{cache['review']['status']}`",
        f"- 在线 LCU：`{report['live_lcu']['status']}`",
        f"- ROFL：`{report['rofl']['status']}`",
        "",
        "| 对局 | 状态 | 原始/规范帧 | 事件 | 阵容 | 对位 | 10 分钟经济差 | 降级/限制 |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for row in cache["matches"]:
        if row["status"] != "parsed":
            lines.append(f"| {row['game_id']} | failed | - | - | - | - | - | {row['error']} |")
            continue
        lines.append(
            f"| {row['game_id']} | parsed | {row['raw_frames']}/{row['normalized_frames']} "
            f"| {row['key_events']} | {row['participants']} | {row['opponent_id'] or '未识别'} "
            f"| {row['lane_gold_at_10m'] if row['lane_gold_at_10m'] is not None else '-'} "
            f"| {', '.join(row['limitations']) or '-'} |"
        )
    review = cache["review"]
    if review["status"] == "passed":
        lines.extend(["", "## 真实缓存复盘", "", review["answer"]])
    lines.extend(["", "## 在线与回放边界", ""])
    lines.append(f"- LCU：{report['live_lcu'].get('error', '已连接并读取')}")
    if report["rofl"]["status"] != "not_requested":
        lines.append(f"- ROFL：{report['rofl'].get('reason', report['rofl'].get('error', '已绑定时间线并分析'))}")
    lines.append("- 离线缓存验收不等于当前客户端在线验收；ROFL 文件内容仅在本机计算哈希，未上传。")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reflow 真实 LCU 缓存、在线客户端与 ROFL 验收")
    parser.add_argument("--cache", type=Path, default=Path("var/match-history.sqlite3"))
    parser.add_argument("--work-dir", type=Path, default=Path("var/real-input-acceptance/work"))
    parser.add_argument("--rofl", type=Path)
    parser.add_argument("--live-limit", type=int, default=3, choices=range(1, 21))
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument("--report", type=Path, default=Path("var/real-input-acceptance/report.json"))
    parser.add_argument("--markdown", type=Path, default=Path("var/real-input-acceptance/report.md"))
    args = parser.parse_args(argv)
    report = run_acceptance(args.cache, args.work_dir, args.rofl, args.live_limit)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.write_text(render_markdown(report), "utf-8")
    print(render_markdown(report))
    if report["status"] == "failed" or (args.require_live and report["status"] != "passed"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
