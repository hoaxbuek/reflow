"""LLM Wiki → 现有 RAG 笔记（Note）的离线编译与校验闸门。

严格复用 ``lol_agent`` 的校验函数与数据模型，不改动 ``src/lol_agent/`` 运行时：
- 状态闸门：仅 ``status: approved`` 进入编译，``pending_review`` / ``rejected`` 跳过。
- Schema 闸门：id 与路径一致、collection 与前缀匹配、各标签合法，并用 ``Note`` 最终校验。
- 文本闸门：``## 检索条目`` 单段无换行且不超过 ``MAX_NOTE_TEXT``（360）字。
- 数值接地闸门：``unsupported_quantity_facts`` 为空，否则报告具体未支撑数值。
- 双向链接体检：扫描 ``[[...]]`` 输出断链告警（默认不阻断），``--strict-links`` 下报错。

默认输出到独立文件 ``var/wiki_knowledge.json``，不覆盖正式 ``knowledge.json``。
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from lol_agent.features.review.citations import unsupported_quantity_facts
from lol_agent.rag.guide_ingest import (
    DRAFT_STATUSES,
    GUIDE_ID,
    MAX_NOTE_TEXT,
    MAX_TITLE,
    MODES,
    POSITIONS,
    load_roster,
    resolve_champions,
)
from lol_agent.rag.retrieval import COLLECTION_PREFIXES, Note

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROSTER = ROOT / "src" / "lol_agent" / "rag" / "champion_names.json"
COLLECTION_ORDER = ("baselines", "signatures", "roles", "methods", "review", "mechanics")
_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_LINK = re.compile(r"\[\[([^\[\]]+)\]\]")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_INT = re.compile(r"-?\d+")
_GUIDE_PREFIX = re.compile(r"^mode/[^/]+/guide-")


# ---------------------------------------------------------------------------
# 轻量 YAML frontmatter 解析（纯 Python，支持扁平键值与字符串/整数列表）
# ---------------------------------------------------------------------------

def _strip_comment(text: str) -> str:
    quote = None
    for index, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "#" and (index == 0 or text[index - 1] in " \t"):
            return text[:index]
    return text


def _split_inline_list(text: str) -> list[str]:
    parts, buf, quote = [], [], None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return parts


def _scalar(raw: str):
    cleaned = _strip_comment(raw).strip()
    if not cleaned:
        return None
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        inner = cleaned[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\") if cleaned[0] == '"' else inner.replace("''", "'")
    if cleaned in ("null", "Null", "NULL", "~"):
        return None
    if cleaned.startswith("[") and cleaned.endswith("]"):
        inner = cleaned[1:-1].strip()
        return [_scalar(part) for part in _split_inline_list(inner)] if inner else []
    if _INT.fullmatch(cleaned):
        return int(cleaned)
    return cleaned


def parse_front_matter(text: str) -> tuple[dict, str]:
    """解析 ``---`` 包裹的扁平 YAML frontmatter，返回 (meta, body)。失败抛 ValueError。"""
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        raise ValueError("缺少以 --- 开头的 YAML frontmatter")
    closing = re.search(r"(?m)^---[ \t]*$", normalized[4:])
    if not closing:
        raise ValueError("frontmatter 缺少闭合的 ---")
    fm_block = normalized[4:4 + closing.start()]
    body = normalized[4 + closing.end():].lstrip("\n")
    meta: dict = {}
    current_key: str | None = None
    for raw_line in fm_block.split("\n"):
        line = raw_line.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") or stripped == "-":
            if current_key is None:
                raise ValueError(f"列表项前没有字段名：{raw_line!r}")
            existing = meta.get(current_key)
            if existing is None:
                meta[current_key] = []
            elif not isinstance(existing, list):
                raise ValueError(f"字段 {current_key} 不能同时是标量与列表")
            item_text = stripped[2:].strip() if stripped != "-" else ""
            meta[current_key].append(_scalar(item_text))
            continue
        if ":" not in stripped:
            raise ValueError(f"无法解析的 frontmatter 行（应为 key: value）：{raw_line!r}")
        key, _, rest = stripped.partition(":")
        current_key = key.strip()
        if not current_key:
            raise ValueError(f"空字段名：{raw_line!r}")
        meta[current_key] = _scalar(rest)
    return meta, body


def parse_sections(body: str) -> dict[str, str]:
    parts: dict[str, list[str]] = {}
    current: str | None = None
    for line in body.splitlines():
        match = _HEADING.match(line)
        if match:
            current = match.group(1).strip()
            parts.setdefault(current, [])
        elif current is not None:
            parts[current].append(line)
    return {name: "\n".join(ls).strip() for name, ls in parts.items()}


def extract_excerpt(raw_section: str | None) -> str:
    """把 ``## 原文摘录`` 的引用块去掉 ``>`` 标记，作为 source_excerpt 参与数值校验。"""
    if not raw_section:
        return ""
    lines = []
    for line in raw_section.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(">"):
            stripped = stripped[1:]
            if stripped.startswith(" "):
                stripped = stripped[1:]
        lines.append(stripped)
    return " ".join("\n".join(lines).split()).strip()


# ---------------------------------------------------------------------------
# 闸门 1-4：状态、Schema、文本、数值接地
# ---------------------------------------------------------------------------

def _as_list(value) -> list | None:
    if value is None:
        return None
    return value if isinstance(value, list) else [value]


def _schema_gate(meta: dict, expected_id: str, roster: dict, text: str) -> tuple[list[str], dict]:
    errors: list[str] = []
    ident = meta.get("id")
    ident_ok = isinstance(ident, str) and 1 <= len(ident) <= 120
    if not ident_ok:
        errors.append(f"id 须为 1-120 字符的字符串，当前为 {ident!r}")
    elif ident != expected_id:
        errors.append(f"id 与页面相对路径不一致：id={ident!r}，路径期望 {expected_id!r}")
    ident_str = ident if isinstance(ident, str) else ""

    collection = meta.get("collection")
    if not isinstance(collection, str) or collection not in COLLECTION_PREFIXES:
        errors.append(f"collection 非法：{collection!r}（可选 {list(COLLECTION_ORDER)}）")
    elif ident_str and not ident_str.startswith(COLLECTION_PREFIXES[collection]):
        errors.append(
            f"collection={collection} 要求 id 以 {list(COLLECTION_PREFIXES[collection])} 为前缀，当前 id={ident_str!r}"
        )
    if collection == "methods" and ident_str:
        parts = ident_str.split("/")
        lib = parts[1] if len(parts) > 2 and parts[0] == "mode" else ""
        if lib not in MODES:
            errors.append(f"methods 页面的 id 须位于 mode/{{ranked,normal,aram,aram_mayhem}}/ 下：{ident_str!r}")

    if _GUIDE_PREFIX.match(ident_str) and not GUIDE_ID.match(ident_str):
        errors.append(f"guide-* 页面 id 不符合 GUIDE_ID 正则（mode/<库>/guide-<ascii-slug>）：{ident_str!r}")

    status = meta.get("status")
    if status not in DRAFT_STATUSES:
        errors.append(f"status 非法：{status!r}（须为 {'/'.join(DRAFT_STATUSES)}）")

    title = meta.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        errors.append(f"title 须为非空字符串且不超过 {MAX_TITLE} 字")

    modes_raw = _as_list(meta.get("modes"))
    if not modes_raw or any(not isinstance(m, str) or m not in MODES for m in modes_raw):
        errors.append(f"modes 须为 {list(MODES)} 的非空子集列表，当前为 {meta.get('modes')!r}")
        modes_norm: list[str] = []
    else:
        modes_norm = list(dict.fromkeys(modes_raw))
        if collection == "methods" and ident_str.startswith("mode/") and len(ident_str.split("/")) > 2:
            folder_lib = ident_str.split("/")[1]
            if folder_lib in MODES and folder_lib not in modes_norm:
                errors.append(f"id 所在目录库 {folder_lib} 未包含在 modes {modes_norm} 中")

    pos_raw = _as_list(meta.get("positions"))
    if pos_raw is None or (isinstance(pos_raw, list) and not pos_raw):
        pos_norm = None
    elif any(not isinstance(p, str) or p not in POSITIONS for p in pos_raw):
        errors.append(f"positions 须为 {list(POSITIONS)} 的子集或 null，当前为 {meta.get('positions')!r}")
        pos_norm = None
    else:
        pos_norm = list(dict.fromkeys(pos_raw))

    ch_raw = _as_list(meta.get("champions")) or []
    if len(ch_raw) > 10:
        errors.append(f"champions 最多 10 个，当前 {len(ch_raw)} 个")
    try:
        ch_norm = resolve_champions([str(c) for c in ch_raw], roster)
    except ValueError as exc:
        errors.append(f"champions 无法解析为 Riot 英雄 ID：{exc}")
        ch_norm = []
    if len(ch_norm) > 10:
        errors.append(f"解析后的 champions 超过 10 个：{len(ch_norm)}")

    kw_raw = meta.get("keywords")
    kw_norm: list[str] = []
    if not isinstance(kw_raw, list) or not (1 <= len(kw_raw) <= 30):
        errors.append("keywords 须为 1-30 项的列表")
    else:
        for item in kw_raw:
            if not isinstance(item, str) or not (2 <= len(item.strip()) <= 80):
                errors.append(f"keyword 须为 2-80 字符的字符串：{item!r}")
            else:
                kw_norm.append(item.strip())

    patch = meta.get("patch")
    if patch is None or isinstance(patch, bool) or not str(patch).strip():
        errors.append(f"patch 须为非空字符串（如 general 或 26.24），当前为 {patch!r}")
        patch_norm = ""
    else:
        patch_norm = str(patch).strip()

    source = meta.get("source")
    if not isinstance(source, str) or not source.strip():
        errors.append("source（来源名称）必填且为非空字符串")

    source_url = meta.get("source_url")
    if source_url is not None and not isinstance(source_url, str):
        errors.append("source_url 须为字符串或省略")

    updated = meta.get("updated_at")
    if not isinstance(updated, str) or not _DATE.fullmatch(updated):
        errors.append(f"updated_at 须为 YYYY-MM-DD 格式：{updated!r}")
    else:
        try:
            datetime.strptime(updated, "%Y-%m-%d")
        except ValueError:
            errors.append(f"updated_at 不是有效日期：{updated!r}")

    source_files = meta.get("source_files")
    if not isinstance(source_files, list) or any(not isinstance(s, str) or not s.strip() for s in source_files):
        errors.append("source_files 须为文件路径字符串列表")

    fields = {
        "id": ident_str,
        "patch": patch_norm,
        "title": title.strip() if isinstance(title, str) else "",
        "source": source.strip() if isinstance(source, str) else "",
        "text": text,
        "keywords": kw_norm,
        "champions": ch_norm,
        "positions": pos_norm,
        "modes": modes_norm,
    }
    return errors, fields


def _text_gate(sections: dict[str, str]) -> tuple[str, list[str]]:
    errors: list[str] = []
    raw = sections.get("检索条目")
    if raw is None:
        return "", ["缺少必需的 `## 检索条目` 小节"]
    text = raw.strip()
    if not text:
        errors.append("`## 检索条目` 内容为空")
    if "\n" in text or "\r" in text:
        errors.append("`## 检索条目` 必须为单段纯文本，不能含换行")
    if len(text) > MAX_NOTE_TEXT:
        errors.append(f"`## 检索条目` 超过 {MAX_NOTE_TEXT} 字上限（当前 {len(text)} 字）")
    return text, errors


# ---------------------------------------------------------------------------
# 双向链接体检
# ---------------------------------------------------------------------------

def _link_candidates(target: str, source_id: str) -> set[str]:
    cleaned = target.split("|", 1)[0].split("#", 1)[0].strip().strip("/")
    if cleaned.startswith("wiki/pages/"):
        cleaned = cleaned[len("wiki/pages/"):]
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    candidates = {cleaned}
    source_dir = source_id.rsplit("/", 1)[0] if "/" in source_id else ""
    if source_dir and "/" not in cleaned and not cleaned.startswith("wiki/"):
        candidates.add(f"{source_dir}/{cleaned}")
    return {c for c in candidates if c}


def _check_links(pages: list[dict], all_ids: set[str]) -> tuple[list[dict], list[str]]:
    broken = []
    warnings = []
    for page in sorted(pages, key=lambda item: item["rel_id"]):
        for raw in _LINK.findall(page["body"]):
            label = raw.strip()
            if not label:
                continue
            candidates = _link_candidates(label, page["rel_id"])
            if not (candidates & all_ids):
                broken.append({"source": page["rel_id"], "target": label})
                warnings.append(f"{page['rel_id']}: 断链 [[{label}]]（未找到对应 wiki 页面）")
    broken.sort(key=lambda item: (item["source"], item["target"]))
    warnings.sort()
    return broken, warnings


# ---------------------------------------------------------------------------
# 编译主函数（纯计算，不写文件）
# ---------------------------------------------------------------------------

def _source_file_warnings(source_files: list, wiki_dir: Path) -> list[str]:
    warnings = []
    for raw in source_files:
        rel = raw.replace("\\", "/")
        candidates = [Path(raw), wiki_dir / raw]
        if rel.startswith("wiki/"):
            candidates.append(wiki_dir / rel[len("wiki/"):])
        elif rel.startswith("raw/"):
            candidates.append(wiki_dir / rel)
        if not any(p.exists() for p in candidates):
            warnings.append(f"source_files 溯源文件当前不存在（不阻断）：{raw}")
    return warnings


def compile_wiki(
    wiki_dir: Path | str = Path("wiki"),
    *,
    strict_links: bool = False,
    roster_path: Path | None = None,
) -> dict:
    """编译 ``wiki_dir/pages`` 下所有 Markdown 页面，返回报告字典（不写任何文件）。"""
    wiki_dir = Path(wiki_dir)
    pages_dir = wiki_dir / "pages"
    roster = load_roster(roster_path or DEFAULT_ROSTER)
    notes: list[dict] = []
    skipped: list[dict] = []
    rejected: list[dict] = []
    warnings: list[str] = []
    link_pages: list[dict] = []
    all_ids: set[str] = set()

    paths = sorted(pages_dir.rglob("*.md")) if pages_dir.is_dir() else []
    for path in paths:
        rel_path = path.relative_to(wiki_dir).as_posix()
        expected_id = path.relative_to(pages_dir).with_suffix("").as_posix()
        raw_text = path.read_text("utf-8-sig")
        try:
            meta, body = parse_front_matter(raw_text)
        except ValueError as exc:
            rejected.append({"path": rel_path, "id": expected_id, "errors": [f"frontmatter 解析失败：{exc}"]})
            all_ids.add(expected_id)
            link_pages.append({"rel_id": expected_id, "body": raw_text})
            continue

        all_ids.add(expected_id)
        if isinstance(meta.get("id"), str) and meta["id"].strip():
            all_ids.add(meta["id"].strip())
        link_pages.append({"rel_id": expected_id, "body": body})

        status = meta.get("status")
        ident_label = meta.get("id") if isinstance(meta.get("id"), str) else expected_id
        # 状态闸门：合法的非 approved 状态直接跳过，不进入后续硬闸门。
        if status in DRAFT_STATUSES and status != "approved":
            skipped.append({"path": rel_path, "id": ident_label, "status": status})
            continue

        sections = parse_sections(body)
        text, text_errors = _text_gate(sections)
        schema_errors, fields = _schema_gate(meta, expected_id, roster, text)
        errors = [*schema_errors, *text_errors]

        # 数值接地闸门：检索条目里的数值必须能在原文摘录中找到。
        if text:
            excerpt = extract_excerpt(sections.get("原文摘录"))
            bad_facts = unsupported_quantity_facts(text, {"source": excerpt}, ["source"])
            if bad_facts:
                errors.append(
                    "数值接地闸门拦截：以下数值未在 `## 原文摘录` 中出现：" + ", ".join(bad_facts)
                )
        if not extract_excerpt(sections.get("原文摘录")):
            errors.append("`## 原文摘录` 为空或缺失（数值接地与溯源需要原文摘录）")

        note = None
        if not errors:
            try:
                note = Note(**fields)
            except ValidationError as exc:
                for item in exc.errors():
                    loc = ".".join(str(part) for part in item.get("loc", ()))
                    errors.append(f"Note 模型校验失败：{loc} {item.get('msg')}")
        if errors or note is None:
            rejected.append({"path": rel_path, "id": ident_label, "errors": errors})
        else:
            notes.append(note.model_dump())
            warnings.extend(_source_file_warnings(meta.get("source_files"), wiki_dir))

    ids = [note["id"] for note in notes]
    dup_ids = sorted({i for i in ids if ids.count(i) > 1})
    if dup_ids:
        kept = []
        seen = set()
        for note in notes:
            if note["id"] in seen:
                rejected.append({"path": note["id"], "id": note["id"], "errors": ["存在重复的 Note.id"]})
                continue
            seen.add(note["id"])
            kept.append(note)
        notes = kept

    notes.sort(key=lambda item: item["id"])
    skipped.sort(key=lambda item: item["path"])
    rejected.sort(key=lambda item: item["path"])
    warnings = sorted(set(warnings))
    broken_links, link_warnings = _check_links(link_pages, all_ids)

    summary = {
        "pages": len(paths),
        "compiled": len(notes),
        "skipped": len(skipped),
        "rejected": len(rejected),
        "broken_links": len(broken_links),
        "strict_links": strict_links,
    }
    return {
        "summary": summary,
        "notes": notes,
        "skipped": skipped,
        "rejected": rejected,
        "broken_links": broken_links,
        "link_warnings": link_warnings,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 产物渲染：index.md、log.md 与知识 JSON
# ---------------------------------------------------------------------------

def render_index(report: dict) -> str:
    summary = report["summary"]
    notes = report["notes"]
    skipped = report["skipped"]
    rejected = report["rejected"]

    lines = [
        "# LLM Wiki 索引与覆盖统计",
        "",
        "> 本文件由 `python -m evals.build_wiki --update-index`（或非 dry-run 构建）自动生成，请勿手工编辑。",
        "",
        "## 总体统计",
        "",
        "| 指标 | 数量 |",
        "| --- | ---: |",
        f"| 页面总数（wiki/pages/**/*.md） | {summary['pages']} |",
        f"| 已通过全部闸门（approved 编译输出） | {summary['compiled']} |",
        f"| 未审核/已拒绝而跳过（pending_review / rejected） | {summary['skipped']} |",
        f"| 被硬闸门拦截（schema / 文本 / 数值接地） | {summary['rejected']} |",
        f"| 双向链接断链告警 | {summary['broken_links']} |",
        "",
        "## 按子库与模式交叉统计",
        "",
        "| 子库（collection） | approved 编译条数 | ranked | normal | aram | aram_mayhem | 待审核页面 | 被拒页面 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for coll in COLLECTION_ORDER:
        sub_notes = [n for n in notes if _note_collection(n["id"]) == coll]
        row_modes = [sum(1 for n in sub_notes if m in n.get("modes", [])) for m in MODES]
        pending = sum(1 for s in skipped if _path_collection(s["path"]) == coll)
        failed = sum(1 for r in rejected if _path_collection(r["path"]) == coll)
        lines.append(
            f"| `{coll}` | {len(sub_notes)} | {row_modes[0]} | {row_modes[1]} | {row_modes[2]} | {row_modes[3]} "
            f"| {pending} | {failed} |"
        )
    lines.extend([
        "",
        "口径说明：一条笔记声明多个 `modes` 时，会在对应的每个模式列各计 1 次。",
        "",
        "## 按模式覆盖统计",
        "",
        "| 模式 | approved 编译条数 | 已覆盖位置标签 | 子库覆盖 |",
        "| --- | ---: | --- | --- |",
    ])
    for mode in MODES:
        sub = [n for n in notes if mode in n.get("modes", [])]
        positions = sorted({p for n in sub for p in (n.get("positions") or [])})
        colls = sorted({_note_collection(n["id"]) for n in sub})
        pos_text = ", ".join(positions) if positions else "未限定（跨位置）"
        coll_text = ", ".join(f"`{c}`" for c in colls) if colls else "-"
        lines.append(f"| `{mode}` | {len(sub)} | {pos_text} | {coll_text} |")
    return "\n".join(lines) + "\n"


def _note_collection(note_id: str) -> str:
    for key, prefixes in COLLECTION_PREFIXES.items():
        if note_id.startswith(prefixes):
            return key
    return "other"


def _path_collection(path: str) -> str:
    rel = path.split("pages/", 1)[-1]
    return _note_collection(rel)


def _append_log(wiki_dir: Path, out_path: Path, report: dict) -> None:
    """追加增量变更日志；若本次编译产物与上次完全一致，则不重复追加。"""
    previous: list[dict] = []
    if out_path.exists():
        try:
            previous = json.loads(out_path.read_text("utf-8"))
        except (OSError, ValueError):
            previous = []
    prev_map = {n["id"]: n for n in previous}
    curr_map = {n["id"]: n for n in report["notes"]}
    added = sorted(set(curr_map) - set(prev_map))
    removed = sorted(set(prev_map) - set(curr_map))
    changed = sorted(k for k in set(curr_map) & set(prev_map) if curr_map[k] != prev_map[k])

    log_path = wiki_dir / "log.md"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        log_path.write_text(
            "# LLM Wiki 增量编译与变更日志\n\n"
            "> 由 `evals/build_wiki.py` 在写入 `--out` 时自动追加（产物与上次完全一致时不重复记录）。\n"
            "> 手工审核状态调整请同步在页面 `## 变更记录` 小节登记。\n",
            "utf-8",
            newline="\n",
        )
    summary = report["summary"]
    if not (added or removed or changed) and "- 输出笔记：" in log_path.read_text("utf-8"):
        return
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = [
        "",
        f"## {stamp}",
        "",
        f"- 输出笔记：{summary['compiled']} 条（新增 {len(added)} / 变更 {len(changed)} / 移除 {len(removed)}）；"
        f"跳过 {summary['skipped']} 页；闸门拦截 {summary['rejected']} 页；断链告警 {summary['broken_links']} 处。",
    ]
    for label, items in (("新增", added), ("变更", changed), ("移除", removed)):
        entry.append(f"- {label}：" + ("、".join(f"`{i}`" for i in items) if items else "无"))
    with log_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(entry) + "\n")


def print_report(report: dict) -> None:
    s = report["summary"]
    print(
        f"Wiki 报告: pages={s['pages']} compiled={s['compiled']} skipped={s['skipped']} "
        f"rejected={s['rejected']} broken_links={s['broken_links']}"
    )
    for item in report["skipped"]:
        print(f"  [SKIP] {item['id']} ({item['status']})")
    for item in report["rejected"]:
        print(f"  [REJECTED 拦截] {item['id']} ({item['path']})")
        for error in item["errors"]:
            print(f"    - {error}")
    if report["link_warnings"]:
        print(f"断链警告（Broken link warnings，{len(report['link_warnings'])} 条，默认不阻断构建）：")
        for warning in report["link_warnings"]:
            print(f"  [WARN] {warning}")
    for warning in report["warnings"]:
        print(f"  [WARN] {warning}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Wiki 页面编译为 RAG Note（带五道校验闸门）")
    parser.add_argument("--wiki-dir", type=Path, default=Path("wiki"), help="wiki 根目录（默认 wiki）")
    parser.add_argument(
        "--out", type=Path, default=Path("var/wiki_knowledge.json"),
        help="输出独立知识 JSON 路径（默认 var/wiki_knowledge.json，不覆盖正式 knowledge.json）",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅校验并打印报告，不写任何文件")
    parser.add_argument("--update-index", action="store_true", help="刷新 wiki/index.md 覆盖统计（非 dry-run）")
    parser.add_argument("--strict-links", action="store_true", help="存在断链时视为构建失败（返回非零退出码）")
    args = parser.parse_args(argv)

    report = compile_wiki(args.wiki_dir, strict_links=args.strict_links)
    print_report(report)

    hard_failed = bool(report["rejected"]) or (args.strict_links and bool(report["broken_links"]))
    if not args.dry_run:
        if args.update_index or not hard_failed:
            args.wiki_dir.mkdir(parents=True, exist_ok=True)
            (args.wiki_dir / "index.md").write_text(render_index(report), "utf-8", newline="\n")
        if not hard_failed:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            _append_log(args.wiki_dir, args.out, report)
            args.out.write_text(json.dumps(report["notes"], ensure_ascii=False, indent=2) + "\n", "utf-8", newline="\n")
            print(f"已写入 {len(report['notes'])} 条 Note -> {args.out}")
    if hard_failed:
        print("构建未通过：存在被闸门拦截的页面" + ("，或 strict-links 下存在断链。" if args.strict_links else "。"))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
