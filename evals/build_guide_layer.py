"""把人工审核通过的攻略草稿合并进 methods 层（knowledge.json）。

- 只合并 ``status == "approved"`` 的草稿；pending_review / rejected 一律忽略。
- 幂等：每次运行先清除全部 ``mode/<库>/guide-`` 旧笔记再整体重建，
  草稿被撤回或改成 rejected 后重跑即消失；其余笔记原样保留。
- 合并前再跑一遍 ``validate_draft``，不合规的草稿直接报错并退出，不写文件。
- id 前缀 ``mode/<库>/guide-<slug>``：属于 mode 原生方法库（methods 子库），
  并带 ``modes`` 标签参与模式路由。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from lol_agent.rag.guide_ingest import GUIDE_ID, load_roster, validate_draft

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / "src" / "lol_agent" / "rag" / "knowledge.json"
ROSTER = ROOT / "src" / "lol_agent" / "rag" / "champion_names.json"
DRAFTS = ROOT / "evals" / "guide_drafts"


def load_approved(drafts_dir: Path, roster: dict) -> tuple[list[dict], list[str]]:
    drafts: list[dict] = []
    errors: list[str] = []
    for path in sorted(drafts_dir.glob("*.draft.json")):
        try:
            payload = json.loads(path.read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 损坏的草稿文件要显式报错
            errors.append(f"{path.name}: 无法解析（{exc}）")
            continue
        for draft in payload.get("drafts", []):
            if not isinstance(draft, dict) or draft.get("status") != "approved":
                continue
            problems = validate_draft(draft, roster=roster)
            if problems:
                errors.extend(problems)
                continue
            if not GUIDE_ID.match(draft["id"]):
                errors.append(f"{draft.get('id')}: id 不合规")
                continue
            drafts.append(draft)
    return drafts, errors


def build(path: Path = KNOWLEDGE, drafts_dir: Path = DRAFTS, roster_path: Path = ROSTER) -> dict:
    roster = load_roster(roster_path)
    approved, errors = load_approved(drafts_dir, roster)
    if errors:
        raise ValueError("草稿校验失败，未写入 knowledge.json：\n" + "\n".join(errors))
    ids = [d["id"] for d in approved]
    if len(ids) != len(set(ids)):
        raise ValueError("approved 草稿存在重复 id")
    items = json.loads(path.read_text("utf-8"))
    out = [item for item in items if not _is_guide(item)]
    notes = [{
        "id": d["id"], "patch": d.get("patch", "general"), "title": d["title"],
        "source": d.get("source") or "攻略摄取（人工审核）", "text": d["text"],
        "keywords": list(d["keywords"]), "champions": list(d.get("champions") or []),
        "positions": list(d["positions"]) if d.get("positions") else None,
        "modes": list(d["modes"]),
    } for d in approved]
    out.extend(notes)
    text = "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in out) + "\n]\n"
    path.write_text(text, "utf-8", newline="\n")
    return {"total": len(out), "approved": len(notes)}


def _is_guide(item: dict) -> bool:
    return bool(GUIDE_ID.match(item.get("id", "")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把已审核的攻略草稿合并进 methods 层")
    parser.add_argument("--drafts", type=Path, default=DRAFTS)
    parser.add_argument("--file", type=Path, default=KNOWLEDGE)
    args = parser.parse_args(argv)
    try:
        result = build(args.file, args.drafts)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1
    print(f"guide layer: approved={result['approved']} total_notes={result['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
