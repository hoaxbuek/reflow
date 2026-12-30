"""Offline end-to-end replay of recorded LCU fixtures for single-match review.

Runs sync -> cache -> review -> same-session follow-up without a League Client by
swapping the LCU connection seam to a FixtureLeagueClient.
Run ``python -m evals.fixture_replay`` to print a JSON summary.
"""
import argparse
import json
import sys
import tempfile
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import timeline_cache
from lol_agent.data_sources.cn.fixture_client import FixtureLeagueClient
from lol_agent.data_sources.cn.timeline import load_review_match, sync_recent
from lol_agent.domain.review import Review
from lol_agent.features.review.service import Service

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "evals" / "fixtures" / "lcu"
CONNECT_TARGETS = (
    "lol_agent.data_sources.cn.lcu.connect",
    "lol_agent.data_sources.cn.timeline.connect",
    "lol_agent.app.api.connect",
)


@contextmanager
def fixture_connects(client):
    """Route every retained LCU connection seam to the fixture client."""
    with ExitStack() as stack:
        for target in CONNECT_TARGETS:
            stack.enter_context(patch(target, lambda _lockfile=None, _client=client: nullcontext(_client)))
        yield client


def run_replay(fixture_dir=FIXTURE_DIR, data_dir=None, user="fixture-user", limit=20):
    if data_dir is None:
        with tempfile.TemporaryDirectory(prefix="reflow-fixture-") as temporary:
            return run_replay(fixture_dir, Path(temporary), user, limit)
    data_dir = Path(data_dir)
    env = {
        "LOL_DATA_DIR": str(data_dir),
        "LOL_MODEL": "",
        "LOL_EMBEDDING_MODEL": "",
        "LOL_MEMORY_BACKEND": "sqlite",
    }
    settings = Settings.from_env(env)
    client = FixtureLeagueClient(fixture_dir)
    with fixture_connects(client):
        synced = sync_recent(settings, user)
        with timeline_cache.archive(settings.data_dir) as db:
            owners = timeline_cache.owners_for_user(db, user)
            history = timeline_cache.read_history(db, owners[0]) if owners else []
        ordered = sorted((str(row["game_id"]) for row in history), key=int)
        if not ordered:
            raise RuntimeError("夹具至少需要一场已同步时间线的对局")
        latest = ordered[-1]
        match = load_review_match(settings, user, game_id=latest)
        question = "15 分钟我落后多少？"
        followup_question = "那 10 分钟呢？"
        service = Service(settings)
        try:
            review = service.run(
                user, "fixture-replay",
                Review(question=question, minute=15, plan=["lane_gold"], match=match),
            )
            followup = service.run(
                user, "fixture-replay",
                Review(question=followup_question, minute=10, plan=["lane_gold"]),
            )
            trace = service.session_trace(user, "fixture-replay", limit=10)
        finally:
            service.close()
    return {
        "fixture": str(Path(fixture_dir).resolve()),
        "data_dir": str(data_dir),
        "user": user,
        "synced": synced,
        "history_count": len(history),
        "cached_match_ids": ordered,
        "review": {
            "match_id": match.match_id,
            "question": question,
            "answer": review["answer"],
            "citations": review["citations"],
        },
        "followup": {
            "question": followup_question,
            "answer": followup["answer"],
            "citations": followup["citations"],
        },
        "trace_statuses": [entry["status"] for entry in trace["entries"]],
    }


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Reflow LCU fixture replay")
    parser.add_argument("--fixture", type=Path, default=FIXTURE_DIR)
    parser.add_argument("--data-dir", type=Path, help="保留缓存目录，默认使用临时目录")
    parser.add_argument("--user", default="fixture-user")
    parser.add_argument("--report", type=Path, help="将完整回放结果写入 JSON")
    args = parser.parse_args(argv)
    summary = run_replay(args.fixture, args.data_dir, args.user)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps({
        "synced": summary["synced"],
        "history_count": summary["history_count"],
        "cached_match_ids": summary["cached_match_ids"],
        "review_answer": summary["review"]["answer"],
        "review_citations": [citation["id"] for citation in summary["review"]["citations"]],
        "followup_answer": summary["followup"]["answer"],
        "followup_citations": [citation["id"] for citation in summary["followup"]["citations"]],
        "trace_statuses": summary["trace_statuses"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
