"""Offline end-to-end replay of recorded LCU fixtures.

Runs sync -> cache -> review -> trends -> training goal -> weekly report ->
comparison without a League Client by swapping the LCU connection seam to a
FixtureLeagueClient. Run ``python -m evals.fixture_replay`` to print a JSON
summary for the bundled fixture set.
"""
import argparse
import json
import tempfile
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.fixture_client import FixtureLeagueClient
from lol_agent.data_sources.cn.timeline import load_review_match, sync_recent
from lol_agent.domain.review import Review
from lol_agent.features.compare.service import compare_matches
from lol_agent.features.reports.service import weekly_report
from lol_agent.features.review.service import Service
from lol_agent.features.training.models import TrainingGoalRequest
from lol_agent.features.training.service import set_training_goal, training_progress
from lol_agent.features.trends.service import trend_series

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "evals" / "fixtures" / "lcu"
CONNECT_TARGETS = (
    "lol_agent.data_sources.cn.lcu.connect",
    "lol_agent.data_sources.cn.timeline.connect",
    "lol_agent.features.training.service.connect",
    "lol_agent.features.trends.service.connect",
    "lol_agent.features.live.service.connect",
    "lol_agent.app.api.connect",
)


@contextmanager
def fixture_connects(client):
    """Route every LCU connection seam to the fixture client."""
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
        trends = trend_series(settings, user, limit)
        service = Service(settings)
        try:
            ordered = [str(match["game_id"]) for match in trends["matches"]]
            if len(ordered) < 2:
                raise RuntimeError("夹具至少需要两场已同步时间线的对局")
            latest, baseline = ordered[-1], ordered[0]
            match = load_review_match(settings, user, game_id=latest)
            question = "15 分钟我落后多少？"
            review = service.run(user, "fixture-replay",
                                 Review(question=question, minute=15, plan=["lane_gold"], match=match))
            goal = set_training_goal(
                settings, service.memory, user,
                TrainingGoalRequest(game_id=baseline, metric="cs", threshold=10),
            )
            progress = training_progress(settings, service.memory, user)
            progress = {
                **progress,
                "goal": progress["goal"].model_dump() if progress["goal"] else None,
                "matches": [sample.model_dump() for sample in progress["matches"]],
            }
            weekly = weekly_report(settings, service.memory, user, limit=20)
            compare = compare_matches(settings, user, [baseline, latest])
        finally:
            service.close()
    return {
        "fixture": str(Path(fixture_dir).resolve()),
        "data_dir": str(data_dir),
        "user": user,
        "synced": synced,
        "history_count": len(trends["matches"]),
        "trends": trends,
        "review": {
            "match_id": match.match_id,
            "question": question,
            "answer": review["answer"],
            "citations": review["citations"],
        },
        "goal": goal.model_dump(),
        "progress": progress,
        "weekly": weekly,
        "compare": compare,
    }


def main(argv=None):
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
        "review_answer": summary["review"]["answer"],
        "review_citations": [citation["id"] for citation in summary["review"]["citations"]],
        "trend_series": summary["trends"]["series"],
        "goal_baseline": summary["goal"]["baseline"]["game_id"],
        "progress": [(sample["game_id"], sample["status"]) for sample in summary["progress"]["matches"]],
        "weaknesses": [item["kind"] for item in summary["weekly"]["weaknesses"]],
        "compare_findings": [item["kind"] for item in summary["compare"]["findings"]],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
