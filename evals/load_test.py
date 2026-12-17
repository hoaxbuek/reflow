import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.domain.review import Review
from lol_agent.features.review.service import Service


def main():
    parser = argparse.ArgumentParser(description="使用样例时间线压测离线复盘")
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--configured-storage", action="store_true", help="使用 .env 配置的记忆后端")
    args = parser.parse_args()
    if args.requests < 1 or args.workers < 1:
        parser.error("请求数和并发数必须为正整数")
    match = load_match(Path(__file__).parents[1] / "examples" / "cn-match.json")
    request = Review(question="15 分钟经济差多少？", minute=15, match=match, plan=["lane_gold"])
    user = "load-test-" + uuid4().hex
    sessions = [f"review-{index}" for index in range(args.requests)]

    with TemporaryDirectory() as tmp:
        settings = (replace(Settings.load(), data_dir=Path(tmp), model="", embedding_model="")
                    if args.configured_storage else Settings(Path(tmp)))
        with closing(Service(settings)) as service:
            def review(session):
                start = perf_counter()
                try:
                    result = service.run(user, session, request)
                    success = result["evidence"][0]["gold_delta"] == match.lane_gold(15)
                except Exception as exc:
                    return False, (perf_counter()-start)*1000, type(exc).__name__
                return success, (perf_counter()-start)*1000, None if success else "wrong_result"

            try:
                start = perf_counter()
                with ThreadPoolExecutor(max_workers=args.workers) as workers:
                    rows = list(workers.map(review, sessions))
                duration = perf_counter()-start
            finally:
                for session in sessions:
                    service.forget_session(user, session)

    latencies = sorted(row[1] for row in rows)
    errors = [row[2] for row in rows if not row[0]]
    print(json.dumps({
        "backend": settings.memory_backend, "requests": len(rows), "workers": args.workers,
        "successes": len(rows)-len(errors), "errors": errors,
        "p50_ms": round(median(latencies), 2), "p95_ms": round(latencies[ceil(len(rows)*0.95)-1], 2),
        "requests_per_second": round(len(rows)/duration, 2),
    }, ensure_ascii=False, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
