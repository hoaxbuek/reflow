import json
from pathlib import Path

from lol_agent.domain.review import Match, PlayerPerformance, Review

ROOT = Path(__file__).resolve().parents[1]
PERFORMANCE_FIELDS = {
    "gold_earned": 100,
    "damage_to_champions": 100,
    "damage_taken": 100,
    "vision_score": 100,
    "wards_placed": 100,
    "wards_killed": 100,
    "time_ccing_others": 100,
    "total_heal": 100,
    "minions_killed": 100,
    "jungle_minions_killed": 0,
}


def load_role_cases():
    return json.loads((ROOT / "evals/role_cases.json").read_text("utf-8"))


def build_match(case):
    player_values = dict(PERFORMANCE_FIELDS)
    opponent_values = dict(PERFORMANCE_FIELDS)
    if case.get("focus") == "farm":
        player_values["minions_killed"] = 50
    elif case.get("focus"):
        field = "damage_to_champions" if case["focus"] == "damage_per_minute" else case["focus"]
        player_values[field] = 50
    return Match(
        match_id=f"ROLE-{case['id']}", server="HN1", patch="general",
        player_champion_id=103, opponent_champion_id=157,
        player_position=case["position"], opponent_position=case["position"],
        frames=[{"minute": 15, "player_gold": 5000, "opponent_gold": 5000, "timestamp_ms": 900000}],
        player_performance=PlayerPerformance(**player_values),
        opponent_performance=PlayerPerformance(**opponent_values),
    )


def run_role_case(service, case):
    result = service.run(
        "role-eval", case["id"],
        Review(question=case["question"], match=build_match(case), plan=["search_notes"]),
    )
    evidence = result["evidence"][0]
    hits = [hit["id"] for hit in [*evidence.get("hits", []), *evidence.get("focus_hits", [])]]
    checks = {
        "tool": evidence["tool"] == "search_notes" and "error" not in evidence,
        "retrieved": case["relevant"] in hits,
        "answer_contains_expected": case["expected"] in result["answer"],
        "answer_cites_relevant": case["relevant"] in result["answer"],
    }
    if case.get("focus"):
        checks["focus"] = (
            evidence["context"]["focus"]["key"] == case["focus"]
            and case["relevant"] in [hit["id"] for hit in evidence.get("focus_hits", [])]
        )
    return {"id": case["id"], "passed": all(checks.values()), "checks": checks, "result": result}
