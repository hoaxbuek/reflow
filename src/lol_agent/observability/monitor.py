"""Read JSONL events from stdin and emit alerts for the current reporting window."""
import argparse
import json
import sys


def summarize(lines, cost_limit, failure_limit, error_rate):
    calls = errors = streak = 0
    cost = 0.0
    durations = []
    alerts = set()
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "usage":
            cost += event.get("estimated_cost") or 0
        if event.get("event") == "tool":
            calls += 1
            failed = event["status"] == "failed"
            errors += int(failed)
            streak = streak + 1 if failed else 0
            if streak >= failure_limit:
                alerts.add("连续工具失败")
        if event.get("event") == "request":
            durations.append(event["elapsed_ms"])
    if calls and errors/calls > error_rate:
        alerts.add("工具错误率超限")
    if cost > cost_limit:
        alerts.add("模型成本超限")
    return {"estimated_cost": cost, "tool_calls": calls, "tool_failure_rate": errors/calls if calls else 0,
            "mean_request_ms": sum(durations)/len(durations) if durations else None, "alerts": sorted(alerts)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cost-limit", type=float, default=5)
    parser.add_argument("--failure-limit", type=int, default=3)
    parser.add_argument("--error-rate", type=float, default=0.1)
    args = parser.parse_args()
    result = summarize(sys.stdin, args.cost_limit, args.failure_limit, args.error_rate)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(1 if result["alerts"] else 0)


if __name__ == "__main__":
    main()
