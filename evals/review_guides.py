"""攻略草稿人工审核工具：逐条过目待审核草稿，改 status 为 approved / rejected。

不需要打开 knowledge.json：人工只审核 ``evals/guide_drafts/*.draft.json`` 里的
新增草稿（每条 1 段正文 + 原文对照），通过后才由 ``build_guide_layer`` 合并入库。

用法：
    python -m evals.review_guides                      # 交互式逐条审核
    python -m evals.review_guides --list               # 只看待审核清单
    python -m evals.review_guides --show <id>          # 看单条详情
    python -m evals.review_guides --approve <id> ...   # 非交互通过（可带 --note）
    python -m evals.review_guides --reject <id> ...
    python -m evals.review_guides --export-md out.md   # 导出可读审核单（浏览器/编辑器看）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRAFTS = ROOT / "evals" / "guide_drafts"
STATUS_LABEL = {"pending_review": "待审核", "approved": "已通过", "rejected": "已驳回"}


def _files(drafts_dir: Path) -> list[Path]:
    return sorted(drafts_dir.glob("*.draft.json"))


def load_drafts(drafts_dir: Path) -> list[tuple[Path, int, dict, dict]]:
    """返回 (文件, 下标, 草稿, 文件负载) 列表；不改任何文件。"""
    rows: list[tuple[Path, int, dict, dict]] = []
    for path in _files(drafts_dir):
        try:
            payload = json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - 损坏文件跳过，由 list 命令提示
            continue
        for i, draft in enumerate(payload.get("drafts", [])):
            if isinstance(draft, dict):
                rows.append((path, i, draft, payload))
    return rows


def pending(drafts_dir: Path) -> list[tuple[Path, int, dict]]:
    return [(p, i, d) for p, i, d, _ in load_drafts(drafts_dir) if d.get("status") == "pending_review"]


def format_draft(draft: dict, index: int | None = None, total: int | None = None) -> str:
    head = f"[{index}/{total}] " if index and total else ""
    lines = [
        f"{head}{draft.get('id', '')}  （{STATUS_LABEL.get(draft.get('status'), draft.get('status'))}）",
        f"标题：{draft.get('title', '')}",
        f"正文：{draft.get('text', '')}",
        f"标签：modes={draft.get('modes')} positions={draft.get('positions')} champions={draft.get('champions')}",
        f"来源：{draft.get('source', '')} {draft.get('source_url', '')}".rstrip(),
    ]
    excerpt = (draft.get("source_excerpt") or "").strip()
    if excerpt and excerpt != (draft.get("text") or "").strip():
        lines.append(f"原文对照：{excerpt}")
    if draft.get("review_notes"):
        lines.append(f"审核备注：{draft['review_notes']}")
    return "\n".join(lines)


def update_status(drafts_dir: Path, ids: list[str], status: str, note: str | None = None
                  ) -> tuple[list[str], list[str]]:
    """把指定 id 的草稿改为 status（可选写 review_notes）；返回 (已更新, 找不到的 id)。"""
    if not (status in {"pending_review", "approved", "rejected"}):
        raise ValueError(status)
    wanted = set(ids)
    updated: list[str] = []
    missing = set(wanted)
    for path in _files(drafts_dir):
        try:
            payload = json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001
            continue
        changed = False
        for draft in payload.get("drafts", []):
            ident = draft.get("id") if isinstance(draft, dict) else None
            if ident in wanted:
                draft["status"] = status
                if note is not None:
                    draft["review_notes"] = note
                changed = True
                updated.append(ident)
                missing.discard(ident)
        if changed:
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            "utf-8", newline="\n")
    return updated, sorted(missing)


def export_markdown(drafts_dir: Path, out_path: Path) -> int:
    """把待审核草稿导出成一份可读 Markdown 审核单（不修改草稿状态）。"""
    rows = pending(drafts_dir)
    lines = ["# 攻略草稿审核单", "", f"待审核 {len(rows)} 条。逐条看「正文」与「原文对照」后，",
             "运行 `python -m evals.review_guides --approve <id>` 或 `--reject <id>`。", ""]
    for idx, (path, _, draft) in enumerate(rows, 1):
        lines += [
            f"## {idx}. {draft.get('title', '')}", "",
            f"- id: `{draft.get('id', '')}`",
            f"- 来源文件: {path.name}",
            f"- 标签: modes={draft.get('modes')} positions={draft.get('positions')} champions={draft.get('champions')}",
            f"- 来源: {draft.get('source', '')} {draft.get('source_url', '')}".rstrip(),
            "", "**正文**", "", draft.get("text", ""), "", "**原文对照**", "",
            draft.get("source_excerpt", ""), "", "---", "",
        ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), "utf-8", newline="\n")
    return len(rows)


def _resolve(rows: list[tuple[Path, int, dict, dict]], query: str) -> tuple[Path, dict]:
    pairs = [(row[0], row[2] if len(row) == 4 else row[1]) for row in rows]
    exact = [(p, d) for p, d in pairs if d.get("id") == query]
    if exact:
        return exact[0]
    partial = [(p, d) for p, d in pairs if query in (d.get("id") or "")]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        raise KeyError(f"找不到草稿：{query}")
    raise KeyError(f"前缀/子串匹配到多条，请写完整 id：{query}")


def interactive(drafts_dir: Path) -> int:
    rows = pending(drafts_dir)
    if not rows:
        print("没有待审核的草稿（status=pending_review）。")
        return 0
    print(f"待审核 {len(rows)} 条：a=通过  r=驳回  s=跳过  q=退出")
    for idx, (path, _, draft) in enumerate(rows, 1):
        print()
        print(format_draft(draft, idx, len(rows)))
        while True:
            choice = input("操作 [a/r/s/q]: ").strip().lower()
            if choice in {"a", "r"}:
                note = input("审核备注（可留空）: ").strip()
                status = "approved" if choice == "a" else "rejected"
                update_status(drafts_dir, [draft["id"]], status, note or None)
                print(f"→ {STATUS_LABEL[status]}")
                break
            if choice == "s":
                break
            if choice == "q":
                print("已退出；未处理的草稿保持 pending_review。")
                return 0
            print("请输入 a / r / s / q")
    print("\n审核结束。运行 `python -m evals.build_guide_layer` 把 approved 草稿合并进知识库。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="攻略草稿人工审核（不直接打开 knowledge.json）")
    parser.add_argument("--drafts", type=Path, default=DRAFTS)
    parser.add_argument("--list", action="store_true", help="列出全部待审核草稿")
    parser.add_argument("--show", nargs="+", metavar="ID", help="查看指定草稿详情（完整 id 或唯一子串）")
    parser.add_argument("--approve", nargs="+", metavar="ID", help="把指定草稿标为 approved")
    parser.add_argument("--reject", nargs="+", metavar="ID", help="把指定草稿标为 rejected")
    parser.add_argument("--note", default="", help="写入 review_notes 的审核备注")
    parser.add_argument("--export-md", type=Path, help="导出可读 Markdown 审核单")
    args = parser.parse_args(argv)

    if args.export_md:
        count = export_markdown(args.drafts, args.export_md)
        print(f"审核单已导出：{args.export_md}（{count} 条待审核）")
        return 0
    if args.list:
        rows = pending(args.drafts)
        if not rows:
            print("没有待审核的草稿。")
            return 0
        for idx, (path, _, draft) in enumerate(rows, 1):
            print(f"{idx}. {draft.get('id', '')}  | {draft.get('title', '')}  | {path.name}")
        return 0
    if args.show:
        rows = load_drafts(args.drafts)
        for query in args.show:
            try:
                path, draft = _resolve(rows, query)
            except KeyError as exc:
                print(f"ERROR: {exc}")
                return 1
            print(format_draft(draft))
            print(f"文件：{path}")
            print()
        return 0
    if args.approve or args.reject:
        missing_total: list[str] = []
        for ids, status in ((args.approve, "approved"), (args.reject, "rejected")):
            if not ids:
                continue
            updated, missing = update_status(args.drafts, ids, status, args.note or None)
            print(f"{STATUS_LABEL[status]}：{len(updated)} 条" + (f"；找不到：{missing}" if missing else ""))
            missing_total.extend(missing)
        print("下一步：python -m evals.build_guide_layer")
        return 1 if missing_total else 0
    return interactive(args.drafts)


if __name__ == "__main__":
    raise SystemExit(main())
