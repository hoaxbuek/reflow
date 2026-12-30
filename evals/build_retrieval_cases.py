import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text("utf-8"))


def main():
    seed = load("retrieval_seed_cases.json")
    for case in seed:
        case.update({"split": "dev", "challenge": "seed"})
    roles = []
    for index, case in enumerate(load("role_cases.json")):
        roles.append({
            "id": f"role-{case['id']}",
            "kind": "knowledge",
            "question": case["question"],
            "position": case.get("position"),
            "relevant": [case["relevant"]],
            "expected": [case["expected"]],
            **({"focus": case["focus"]} if case.get("focus") else {}),
            "split": "test" if index % 3 == 0 else "dev",
            "challenge": "role",
        })
    paraphrases = load("retrieval_paraphrases.json")
    for case in paraphrases:
        case.update({"kind": "knowledge", "split": "test", "challenge": "paraphrase"})
    negatives = load("retrieval_hard_negatives.json")
    for case in negatives:
        case.update({"split": "test", "challenge": "hard_negative"})
    cases = [*seed, *roles, *paraphrases, *negatives]
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("检索用例 ID 必须唯一")
    if len(cases) != 70:
        raise ValueError(f"扩展集应为 70 条，实际为 {len(cases)}")
    if {case["split"] for case in cases} != {"dev", "test"}:
        raise ValueError("扩展集必须同时包含 dev/test")
    output = ROOT / "retrieval_cases.json"
    output.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"wrote {len(cases)} cases to {output}")


if __name__ == "__main__":
    main()
