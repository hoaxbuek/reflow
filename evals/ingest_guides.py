"""教学内容摄取管线 CLI：攻略原文 → methods 层草稿（待人工审核）。

流程：
    python -m evals.ingest_guides --in examples
    # 人工审核 evals/guide_drafts/*.draft.json，把 status 改为 approved / rejected
    python -m evals.build_guide_layer

- 输入目录支持 .md / .txt / .html，带 ``---`` front matter（title/source/source_url/
  mode/positions/champions/patch 可选）；mode 缺失时从正文推断，推断不出报错。
- 离线默认路径确定性切块（按小节 + 句子边界，≤360 字）；``--model`` 启用 LLM
  蒸馏（失败或校验不过时自动回退离线切块）。
- 重复运行幂等：同一 id 且内容未变的草稿保留人工审核状态；内容变了重置为
  pending_review。管线只产出草稿，绝不直接写 knowledge.json。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from pydantic import BaseModel, Field

from lol_agent.rag.guide_ingest import (
    clean_guide,
    distill_sections,
    load_roster,
    parse_front_matter,
    parse_sections,
    slugify,
    validate_draft,
)

ROOT = Path(__file__).resolve().parents[1]
ROSTER = ROOT / "src" / "lol_agent" / "rag" / "champion_names.json"
DEFAULT_OUT = ROOT / "evals" / "guide_drafts"
PROMPT = Path(__file__).with_name("guide_distill.v1.md")
SUFFIXES = (".md", ".txt", ".html", ".htm")


class DistilledNote(BaseModel):
    title: str = Field(default="")
    text: str = Field(default="")
    keywords: list[str] = Field(default_factory=list)


def _llm_distill(model: str, heading: str, content: str):
    """可选 LLM 蒸馏：返回单个 DistilledNote 或 None（调用/解析失败）。"""
    try:
        from lol_agent.core.message import model_messages
        from lol_agent.llm.provider import chat_provider

        chat = chat_provider(model, timeout=90).with_structured_output(DistilledNote)
        rubric = PROMPT.read_text("utf-8")
        payload = json.dumps({"heading": heading, "content": content}, ensure_ascii=False)
        note = chat.invoke(model_messages(rubric, payload))
        return note if isinstance(note, DistilledNote) else None
    except Exception:  # noqa: BLE001 - 供应商故障/结构解析失败一律回退离线路径
        return None


def _apply_llm(model: str, meta: dict, sections: list[tuple[str, str]],
               source_slug: str, roster: dict, source_file: str) -> list[dict]:
    """用 LLM 逐节重写；任一节失败/不合规就对该节回退离线切块结果。"""
    out: list[dict] = []
    for index, (heading, content) in enumerate(sections, start=1):
        candidate = _llm_distill(model, heading, content)
        if candidate is not None and not candidate.text.strip():
            # LLM 判定该节是广告/目录/无方法：尊重留空，不生成笔记、不回退
            continue
        draft = _draft_from_llm(candidate, heading, meta, sections, source_slug,
                                roster, source_file, index, content) if candidate else None
        if draft is not None and validate_draft(draft, roster=roster):
            draft = None
        if draft is None:
            out.extend(distill_sections(meta, [(heading, content)], source_slug,
                                        roster=roster, source_file=source_file, start_index=index))
        else:
            out.append(draft)
    return out


def _draft_from_llm(note: DistilledNote, heading: str, meta: dict, sections,
                    source_slug: str, roster: dict, source_file: str, index: int,
                    original: str) -> dict:
    from lol_agent.rag.guide_ingest import (
        build_draft,
        extract_keywords,
        meta_list,
        resolve_champions,
        resolve_modes,
        resolve_positions,
    )

    content = " ".join(note.text.split())
    title = (note.title.strip() or heading).strip()[:80]
    modes = resolve_modes(meta, "\n".join(body for _, body in sections))
    draft = build_draft(
        ident=f"mode/{modes[0]}/guide-{source_slug}-{slugify(heading, f's{index}')}",
        title=title, text=content, heading=heading, meta=meta, modes=modes,
        positions=resolve_positions(meta), champions=resolve_champions(meta_list(meta.get("champions")), roster),
        source_file=source_file,
    )
    keywords = [k.strip() for k in note.keywords if isinstance(k, str) and 2 <= len(k.strip()) <= 80]
    draft["keywords"] = keywords or extract_keywords(heading or title, content)
    draft["source_excerpt"] = " ".join(original.split())
    return draft


def ingest_file(path: Path, out_dir: Path, *, roster: dict, model: str = "", source_root: Path | None = None) -> dict:
    rel = str(path.relative_to(source_root)) if source_root else path.name
    raw = path.read_text("utf-8-sig", errors="replace")
    text = clean_guide(raw, path.suffix)
    meta, body = parse_front_matter(text)
    if not meta.get("title"):
        first = next((line[2:].strip() for line in body.split("\n") if line.startswith("# ")), "")
        meta["title"] = first or path.stem
    sections = parse_sections(body)
    if not sections:
        return {"file": rel, "drafts": [], "errors": [f"{rel}: 正文为空或没有可切分的小节"]}
    source_slug = slugify(meta.get("slug") or path.stem, "")
    if not source_slug:
        # 纯中文文件名：用相对路径哈希兜底，避免多个文件都落到 "guide" 互相覆盖
        source_slug = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:8]
    try:
        drafts = (_apply_llm(model, meta, sections, source_slug, roster, rel) if model
                  else distill_sections(meta, sections, source_slug, roster=roster, source_file=rel))
    except ValueError as exc:  # 未知英雄/未知模式/非法位置：整份文件拒收
        return {"file": rel, "drafts": 0, "errors": [f"{rel}: {exc}"]}
    target = out_dir / f"{source_slug}.draft.json"
    existing: dict[str, dict] = {}
    if target.exists():
        try:
            payload = json.loads(target.read_text("utf-8"))
            existing = {d.get("id"): d for d in payload.get("drafts", []) if isinstance(d, dict)}
        except Exception:  # noqa: BLE001 - 旧草稿损坏则视为无旧状态
            existing = {}
    kept: list[dict] = []
    errors: list[str] = []
    seen: set[str] = set()
    for draft in drafts:
        if draft["id"] in seen:
            errors.append(f"{draft['id']}: 重复 id")
            continue
        seen.add(draft["id"])
        problems = validate_draft(draft, roster=roster)
        if problems:
            errors.extend(problems)
            continue
        old = existing.get(draft["id"])
        if old and old.get("text") == draft.get("text") and old.get("title") == draft.get("title"):
            draft["status"] = old.get("status", "pending_review")
            draft["review_notes"] = old.get("review_notes", "")
        kept.append(draft)
    payload = {
        "version": 1,
        "source_file": rel,
        "source": meta.get("source", rel),
        "source_url": meta.get("source_url", ""),
        "drafts": kept,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    if not errors:
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8", newline="\n")
    return {"file": rel, "drafts": len(kept), "errors": errors, "target": str(target)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="攻略原文 → methods 层草稿（待人工审核）")
    parser.add_argument("--in", dest="source", type=Path, required=True, help="攻略原文目录")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="草稿输出目录")
    parser.add_argument("--model", default="", help="可选：LLM 蒸馏模型名；缺省走离线切块")
    args = parser.parse_args(argv)
    roster = load_roster(ROSTER)
    out_resolved = args.out.resolve()
    files = sorted(
        p for p in args.source.rglob("*") if p.is_file() and p.suffix.lower() in SUFFIXES
        and out_resolved not in p.resolve().parents
    )
    if not files:
        print(f"no guide files under {args.source}")
        return 1
    total_drafts, failed = 0, 0
    for path in files:
        result = ingest_file(path, args.out, roster=roster, model=args.model, source_root=args.source)
        total_drafts += result["drafts"]
        print(f"{result['file']}: drafts={result['drafts']}")
        for error in result["errors"]:
            failed += 1
            print(f"  ! {error}")
    print(f"done: files={len(files)} drafts={total_drafts} errors={failed} -> {args.out}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
