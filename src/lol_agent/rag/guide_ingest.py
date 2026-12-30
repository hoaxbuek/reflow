"""教学内容摄取管线：攻略原文 → methods 层草稿笔记。

四个阶段都是纯函数，CLI 见 ``evals/ingest_guides.py``：

1. 采集/清洗：``clean_guide``（HTML 剥标签保留标题与段落，md/txt 归一化换行）；
2. 解析：``parse_front_matter`` + ``parse_sections``（按 ``##`` 小节切分）；
3. 蒸馏：``distill_sections``（默认按小节/句子切块；可选 LLM 重写）；
4. 校验：``validate_draft``（长度、单行、ID 形状、模式/位置/英雄合法性、
   数值必须能在原文出处里找到，杜绝编造数字）。

草稿只是待审核队列：``evals/build_guide_layer.py`` 只把人工标为
``approved`` 的草稿合并进 ``knowledge.json``（id 前缀 ``mode/<库>/guide-``）。
管线本身不写知识库，也不联网（LLM 蒸馏需显式传入 model）。
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from lol_agent.domain.knowledge_base import infer_library_from_question

MODES = ("ranked", "normal", "aram", "aram_mayhem")
POSITIONS = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
MAX_NOTE_TEXT = 360
MAX_TITLE = 80
GUIDE_ID = re.compile(r"^mode/(?:ranked|normal|aram|aram_mayhem)/guide-[a-z0-9]+(?:-[a-z0-9]+)*$")
DRAFT_STATUSES = ("pending_review", "approved", "rejected")

_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_SENTENCE = re.compile(r"[^。！？；!?;]+[。！？；!?;]?")
_ASCII_SLUG = re.compile(r"[^a-z0-9]+")


def clean_guide(raw: str, suffix: str = ".md") -> str:
    """把攻略原文规整成纯文本（HTML 保留 ``##`` 级小节标题，确保可切节）。"""
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if suffix.lower() in {".html", ".htm"}:
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
        text = re.sub(r"(?is)<h[1-6][^>]*>(.*?)</h[1-6]>",
                      lambda m: "\n## " + _strip_tags(m.group(1)) + "\n", text)
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        text = re.sub(r"(?i)</(p|li|div|tr|section|article)>", "\n", text)
        text = _strip_tags(text)
        text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    out, blank = [], False
    for line in lines:
        if not line:
            if not blank:
                out.append("")
            blank = True
        else:
            out.append(line)
            blank = False
    return "\n".join(out).strip() + "\n"


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """解析 ``---`` 包裹的简单 front matter（``key: value``），返回 (meta, body)。"""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    meta: dict[str, str] = {}
    for line in text[4:end].split("\n"):
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip('"').strip("'").strip()
        if key and value:
            meta[key] = value
    return meta, text[end + len("\n---\n"):].lstrip("\n")


def parse_sections(body: str) -> list[tuple[str, str]]:
    """按 ``##`` 及以上小节切分；没有小节时返回 [("", 全文)]。

    一级标题 ``# 文档标题`` 视为文章标题，不单独成为小节；首个标题之前的
    导语段落也会保留（挂空标题），不会在遇到第一个 ``##`` 时被丢掉。
    """
    sections: list[tuple[str, str]] = []
    heading: str | None = None
    buf: list[str] = []

    def flush() -> None:
        content = "\n".join(buf).strip()
        if content:
            sections.append((heading or "", content))
        buf.clear()

    for line in body.split("\n"):
        match = _HEADING.match(line)
        if match:
            flush()
            heading = match.group(2) if len(match.group(1)) >= 2 else ""
        else:
            buf.append(line)
    flush()
    if not sections:
        plain = body.strip()
        return [("", plain)] if plain else []
    # 合并前置无标题段落与后续空标题段落
    merged: list[tuple[str, str]] = []
    for head, content in sections:
        if merged and not head:
            prev_head, prev_content = merged[-1]
            merged[-1] = (prev_head, (prev_content + "\n" + content).strip())
        elif content:
            merged.append((head, content))
    return merged


def split_text(text: str, limit: int = MAX_NOTE_TEXT) -> list[str]:
    """按句子边界把长段落切成不超过 ``limit`` 的块；超长单句硬切。"""
    text = " ".join(text.split())
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""
    for sentence in _SENTENCE.findall(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:limit])
            sentence = sentence[limit:]
        if len(current) + len(sentence) <= limit:
            current += sentence
        else:
            if current:
                chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return [chunk for chunk in chunks if chunk]


def slugify(text: str, fallback: str) -> str:
    slug = _ASCII_SLUG.sub("-", text.lower()).strip("-")
    return slug[:40].strip("-") or fallback


_KEYWORD_TERMS = (
    "兵线", "补刀", "等级", "换血", "回城", "视野", "经济", "团战", "站位", "资源",
    "小龙", "先锋", "大龙", "传送", "游走", "野区", "击杀", "阵亡", "技能", "冷却",
    "装备", "符文", "线权", "推塔", "开局", "对线", "节奏", "分工", "目标",
)


def extract_keywords(heading: str, text: str, limit: int = 8) -> list[str]:
    """标题分词 + 领域词兜底；每个关键词 2–80 字符，不产生任意字串片段。"""
    words: list[str] = []
    for part in re.split(r"[、，,；;/：:\s·]+", heading):
        if 2 <= len(part) <= 80 and part not in words:
            words.append(part)
    if not words and 2 <= len(heading) <= 80:
        words = [heading]
    for term in _KEYWORD_TERMS:
        if len(words) >= limit:
            break
        if term in text and term not in words:
            words.append(term)
    return words[:30]


def load_roster(path: Path) -> dict[str, dict]:
    """返回 ``{id: {"name": 中文名, "en": 英文id}}``；文件缺失时返回空表。"""
    if not path.exists():
        return {}
    payload = json.loads(path.read_text("utf-8"))
    return payload.get("champions", {})


def resolve_champions(tokens: list[str], roster: dict[str, dict]) -> list[int]:
    """把 id / 英文 id / 中文名统一解析为 Riot 英雄数字 id；未知名称抛 ValueError。"""
    if not roster:
        return [int(t) for t in tokens if str(t).isdigit()]
    by_en = {meta.get("en", "").casefold(): int(cid) for cid, meta in roster.items()}
    by_name = {meta.get("name", ""): int(cid) for cid, meta in roster.items()}
    result: list[int] = []
    for raw in tokens:
        token = str(raw).strip()
        if not token:
            continue
        if token.isdigit():
            cid = int(token)
            if str(cid) not in roster:
                raise ValueError(f"未知英雄 id：{token}")
        elif token.casefold() in by_en:
            cid = by_en[token.casefold()]
        elif token in by_name:
            cid = by_name[token]
        else:
            raise ValueError(f"未知英雄：{token}")
        if cid not in result:
            result.append(cid)
    return result


def meta_list(value: str | None) -> list[str]:
    """把 front matter 里的逗号/顿号/空白分隔列表拆成字符串列表。"""
    if not value:
        return []
    return [part.strip() for part in re.split(r"[,，、\s]+", value) if part.strip()]


_meta_list = meta_list


def resolve_modes(meta: dict[str, str], body: str) -> list[str]:
    """front matter 的 ``mode`` 优先；否则从正文措辞推断，推断不出时报错。"""
    raw = _meta_list(meta.get("mode") or meta.get("modes"))
    modes = [m.lower() for m in raw if m.lower() in MODES]
    if raw and not modes:
        raise ValueError(f"未知模式：{meta.get('mode')}（可选 {', '.join(MODES)}）")
    if not modes:
        inferred = infer_library_from_question(body)
        if inferred:
            modes = [inferred]
    if not modes:
        raise ValueError("无法确定模式：请在 front matter 写 mode: ranked|normal|aram|aram_mayhem")
    return modes


def resolve_positions(meta: dict[str, str]) -> list[str] | None:
    """位置标签（可选）。写了非法位置直接报错，空表示对所有位置可见。"""
    raw = [p.upper() for p in _meta_list(meta.get("positions"))]
    unknown = [p for p in raw if p not in POSITIONS]
    if unknown:
        raise ValueError(f"未知位置：{', '.join(unknown)}（可选 {', '.join(POSITIONS)}）")
    return raw or None


def build_draft(
    *, ident: str, title: str, text: str, heading: str, meta: dict[str, str],
    modes: list[str], positions: list[str] | None, champions: list[int],
    source_file: str,
) -> dict:
    return {
        "id": ident,
        "status": "pending_review",
        "title": title,
        "text": text,
        "keywords": extract_keywords(heading or title, text),
        "modes": list(modes),
        "positions": positions,
        "champions": list(champions),
        "patch": meta.get("patch", "general"),
        "source": meta.get("source", source_file),
        "source_url": meta.get("source_url", ""),
        "source_file": source_file,
        "source_excerpt": " ".join(text.split()),
        "review_notes": "",
    }


def distill_sections(
    meta: dict[str, str], sections: list[tuple[str, str]], source_slug: str,
    *, roster: dict[str, dict] | None = None, source_file: str = "", start_index: int = 1,
) -> list[dict]:
    """把攻略小节蒸馏成草稿笔记列表（离线模板路径，确定性、幂等）。

    - 每个小节按句子边界切成 ≤360 字的块，一块一条笔记；
    - 标题取小节标题（续块加 ``（续 N）``）；
    - 数值校验不通过时草稿仍生成但标记 ``review_notes``，由 validate 拦截。
    """
    roster = roster or {}
    body = "\n".join(content for _, content in sections)
    modes = resolve_modes(meta, body)
    positions = resolve_positions(meta)
    champions = resolve_champions(_meta_list(meta.get("champions")), roster)
    doc_title = meta.get("title", "").strip()
    drafts: list[dict] = []
    used: set[str] = set()
    for index, (heading, content) in enumerate(sections, start=start_index):
        heading = heading.strip() or doc_title or f"第 {index} 节"
        chunks = split_text(content)
        for part, chunk in enumerate(chunks, start=1):
            head_slug = slugify(heading, f"s{index}")
            suffix = f"-p{part}" if len(chunks) > 1 else ""
            ident = f"mode/{modes[0]}/guide-{source_slug}-{head_slug}{suffix}"
            n = 2
            while ident in used:
                ident = f"mode/{modes[0]}/guide-{source_slug}-{head_slug}{suffix}-{n}"
                n += 1
            used.add(ident)
            title = heading if len(chunks) == 1 else f"{heading}（续 {part}）"
            drafts.append(build_draft(
                ident=ident, title=title[:MAX_TITLE], text=chunk, heading=heading,
                meta=meta, modes=modes, positions=positions, champions=champions,
                source_file=source_file,
            ))
    return drafts


def validate_draft(draft: dict, *, roster: dict[str, dict] | None = None) -> list[str]:
    """返回草稿的错误列表；空列表表示可以进入审核/合并。"""
    errors: list[str] = []
    ident = draft.get("id", "")
    if not GUIDE_ID.match(ident or ""):
        errors.append(f"id 不合规：{ident!r}（应为 mode/<库>/guide-<slug>）")
    if draft.get("status") not in DRAFT_STATUSES:
        errors.append(f"status 不合规：{draft.get('status')!r}")
    title = draft.get("title", "")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        errors.append(f"{ident}: title 为空或超过 {MAX_TITLE} 字")
    text = draft.get("text", "")
    if not isinstance(text, str) or not text.strip():
        errors.append(f"{ident}: text 为空")
    else:
        if "\n" in text:
            errors.append(f"{ident}: text 不能含换行")
        if len(text) > MAX_NOTE_TEXT:
            errors.append(f"{ident}: text 超过 {MAX_NOTE_TEXT} 字（{len(text)}）")
        excerpt = draft.get("source_excerpt") or ""
        from lol_agent.features.review.citations import unsupported_quantity_facts

        bad = unsupported_quantity_facts(text, {"source": excerpt}, ["source"])
        if bad:
            errors.append(f"{ident}: 数值未在原文出现（{', '.join(bad)}）")
    modes = draft.get("modes") or []
    if not modes or any(m not in MODES for m in modes):
        errors.append(f"{ident}: modes 必须是 {', '.join(MODES)} 的非空子集")
    positions = draft.get("positions")
    if positions is not None:
        if not isinstance(positions, list) or any(p not in POSITIONS for p in positions):
            errors.append(f"{ident}: positions 含非法值：{positions!r}")
    champions = draft.get("champions") or []
    if not isinstance(champions, list) or any(not isinstance(c, int) or c < 1 for c in champions):
        errors.append(f"{ident}: champions 必须是英雄数字 id 列表")
    elif roster and any(str(c) not in roster for c in champions):
        errors.append(f"{ident}: champions 含名册外英雄：{champions!r}")
    keywords = draft.get("keywords") or []
    if not isinstance(keywords, list) or not keywords:
        errors.append(f"{ident}: keywords 不能为空")
    elif any(not isinstance(k, str) or not (2 <= len(k) <= 80) for k in keywords):
        errors.append(f"{ident}: keywords 每项应为 2–80 字符")
    if not isinstance(draft.get("source_excerpt"), str) or not draft.get("source_excerpt", "").strip():
        errors.append(f"{ident}: 缺少 source_excerpt（审核对照原文）")
    return errors
