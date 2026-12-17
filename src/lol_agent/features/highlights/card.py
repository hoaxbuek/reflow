"""Annotated recap card renderer (light theme, Pillow).

The card summarizes the cached match result, champion/opponent, key metrics,
top highlight windows and evidence source IDs. It never draws or claims a
replay video; the footer explicitly states that only window metadata is shown.
"""
from io import BytesIO
from pathlib import Path
import re

WIDTH = 1200
PAD = 44
GAP = 12

BG = "#f3f5f7"
PANEL = "#ffffff"
INSET = "#f7f9fb"
BORDER = "#d9e0e6"
STRONG = "#15202b"
TEXT = "#3b4855"
DIM = "#6f7c89"
TEAL = "#0b8f7f"
TEAL_SOFT = "#e6f4f2"
RED = "#d1434f"
RED_SOFT = "#fbeaec"
GOLD = "#b7791f"
GOLD_SOFT = "#fbf2e4"

_BOLD_FONTS = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)
_REGULAR_FONTS = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/Deng.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)
_MONO_FONTS = (
    "C:/Windows/Fonts/consola.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    _REGULAR_FONTS[0],
)

_KIND_COLORS = {
    "gold_crossing": GOLD,
    "gold_swing": GOLD,
    "objective": TEAL,
    "building": GOLD,
    "skirmish": RED,
    "death": RED,
    "kill": TEAL,
    "event": DIM,
}


class RecapCardUnavailable(RuntimeError):
    """Raised when Pillow or a usable font is unavailable."""


def _font(size: int, bold: bool = False, mono: bool = False):
    from PIL import ImageFont
    candidates = _MONO_FONTS if mono else _BOLD_FONTS if bold else _REGULAR_FONTS
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - older Pillow
        return ImageFont.load_default()


def _wrap(draw, text, font, max_width: int) -> list[str]:
    text = str(text or "").strip()
    if not text:
        return [""]
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        tokens = re.findall(r"[A-Za-z0-9_@.:+#/–\-]+|\s+|.", paragraph)
        line = ""
        for token in tokens:
            candidate = line + token
            if draw.textlength(candidate, font=font) <= max_width:
                line = candidate
                continue
            if line.strip():
                lines.append(line.rstrip())
                line = ""
            if token.isspace():
                continue
            if draw.textlength(token, font=font) > max_width:
                cut = len(token)
                while cut > 1 and draw.textlength(token[:cut], font=font) > max_width:
                    cut -= 1
                lines.append(token[:cut])
                token = token[cut:]
            line = token
        if line.strip() or not lines:
            lines.append(line.rstrip())
    return lines or [""]


def _card_metrics(metrics: list[dict]) -> list[dict]:
    def find(key):
        return next((item for item in metrics if item.get("key") == key), None)
    ordered = []
    for key in ("kda", "cs"):
        item = find(key)
        if item:
            ordered.append(item)
    gold_deltas = [item for item in metrics if str(item.get("key", "")).startswith("gold_delta_")]
    preferred = find("gold_delta_15") or (gold_deltas[0] if gold_deltas else None)
    if preferred:
        ordered.append(preferred)
    deaths = find("deaths")
    if deaths:
        ordered.append(deaths)
    for key in ("gold_earned", "damage_to_champions", "vision_score"):
        item = find(key)
        if item:
            ordered.append(item)
    cs_delta = find("cs_delta_15") or next(
        (item for item in metrics if str(item.get("key", "")).startswith("cs_delta_")), None)
    if cs_delta:
        ordered.append(cs_delta)
    seen = {id(item) for item in ordered}
    for item in metrics:
        if len(ordered) >= 8:
            break
        if id(item) not in seen:
            ordered.append(item)
            seen.add(id(item))
    return ordered[:8]


def render_recap_png(payload: dict) -> bytes:
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RecapCardUnavailable(
            "未安装 Pillow，无法生成 PNG 战报卡片；可改用 format=json 获取结构化数据。") from exc

    measure_image = Image.new("RGB", (WIDTH, 10), BG)
    measure = ImageDraw.Draw(measure_image)

    f_kicker = _font(13, bold=True)
    f_game = _font(13, mono=True)
    f_title = _font(30, bold=True)
    f_meta = _font(14)
    f_badge = _font(14, bold=True)
    f_metric_label = _font(12)
    f_metric_value = _font(22, bold=True)
    f_metric_note = _font(12)
    f_section = _font(13, bold=True)
    f_hl_title = _font(16, bold=True)
    f_hl_time = _font(13, mono=True)
    f_body = _font(14)
    f_small = _font(12)
    f_small_bold = _font(12, bold=True)
    f_footer = _font(12)
    f_evidence = _font(12, mono=True)

    content_x = PAD
    content_w = WIDTH - PAD * 2
    header = payload or {}
    result = header.get("result") or "结果未知"
    win = header.get("win")
    if win is True:
        result_color, result_soft = TEAL, TEAL_SOFT
    elif win is False:
        result_color, result_soft = RED, RED_SOFT
    else:
        result_color, result_soft = DIM, INSET
    champion = (header.get("champion") or {}).get("label") or "未确认英雄"
    opponent = (header.get("opponent") or {}).get("label") or "未确认对位"
    headline = f"{champion}  vs  {opponent}"
    meta_parts = [header.get("server") or "", f"版本 {header.get('patch') or '未知'}",
                  f"队列 {header.get('queue_id') if header.get('queue_id') is not None else '未知'}",
                  f"时长 {header.get('duration_label') or '—'}"]
    if header.get("position"):
        meta_parts.insert(0, str(header["position"]))
    meta_line = " · ".join(part for part in meta_parts if part)
    started = header.get("started_at") or ""
    if started:
        meta_line = f"{meta_line} · 开始 {started}"

    # ---- layout measurement ----
    metrics = _card_metrics(header.get("metrics") or [])
    metric_cols = 4
    metric_rows = max(1, (len(metrics) + metric_cols - 1) // metric_cols) if metrics else 0
    metric_cell_w = (content_w - (metric_cols - 1) * GAP) / metric_cols
    metric_cell_h = 82
    metrics_height = metric_rows * metric_cell_h + max(0, metric_rows - 1) * GAP

    highlights = header.get("top_highlights") or []
    hl_layout = []
    for item in highlights:
        reason_lines = _wrap(measure, item.get("reason") or "", f_body, content_w - 76)[:2]
        evidence = " · ".join(str(source) for source in (item.get("evidence") or [])[:4])
        evidence_lines = _wrap(measure, f"证据 {evidence}" if evidence else "", f_small,
                               content_w - 76)[:1]
        height = 26 + len(reason_lines) * 20 + (18 if evidence_lines and evidence_lines[0] else 0) + 18
        hl_layout.append((item, reason_lines, evidence_lines, max(58, height)))

    evidence_text = " · ".join(str(source) for source in (header.get("evidence_ids") or []))
    evidence_wrapped = _wrap(measure, evidence_text or "暂无可列出的证据编号", f_evidence,
                             content_w - 32)[:3]
    media = header.get("media") or {}
    media_note = media.get("note") or "仅时间窗元数据，未附带或生成回放视频。"
    media_note_en = media.get("note_en") or ""
    limitations = header.get("limitations") or []
    media_wrapped = _wrap(measure, media_note, f_small, content_w - 32)[:2]
    en_wrapped = _wrap(measure, media_note_en, f_small, content_w - 32)[:1] if media_note_en else []
    limit_wrapped = _wrap(measure, limitations[0], f_small, content_w - 32)[:2] if limitations else []
    evidence_box_h = 34 + len(evidence_wrapped) * 18 + 12 + len(media_wrapped) * 17 + \
        len(en_wrapped) * 17 + (8 + len(limit_wrapped) * 17 if limit_wrapped else 0)

    highlights_height = 34 + sum(row[3] for row in hl_layout) + max(0, len(hl_layout) - 1) * 10
    if not hl_layout:
        highlights_height = 34 + 36

    top_y = 28
    panel_top = top_y
    content_top = panel_top + 26
    header_height = 176
    section_gap = 18
    panel_bottom = (content_top + header_height + section_gap + metrics_height + section_gap +
                    highlights_height + section_gap + evidence_box_h + 22 + 30)
    height = int(panel_bottom + 26)

    image = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 8), fill=TEAL)
    draw.rounded_rectangle((PAD - 18, panel_top, WIDTH - PAD + 18, panel_bottom),
                           radius=14, fill=PANEL, outline=BORDER, width=1)

    # ---- header ----
    y = content_top
    draw.text((content_x, y), "REFLOW · MATCH RECAP · 战报卡片", font=f_kicker, fill=DIM)
    game_id = str(header.get("game_id") or header.get("match_id") or "")
    if game_id:
        game_w = draw.textlength(game_id, font=f_game)
        draw.text((WIDTH - PAD - game_w, y), game_id, font=f_game, fill=DIM)
    y += 24
    badge_w = max(64, draw.textlength(result, font=f_badge) + 28)
    badge_x = WIDTH - PAD - badge_w
    draw.rounded_rectangle((badge_x, y - 2, badge_x + badge_w, y + 28), radius=15,
                           fill=result_soft, outline=result_color, width=1)
    result_w = draw.textlength(result, font=f_badge)
    draw.text((badge_x + (badge_w - result_w) / 2, y + 3), result, font=f_badge, fill=result_color)
    draw.text((content_x, y), headline, font=f_title, fill=STRONG)
    y += 48
    draw.text((content_x, y), meta_line, font=f_meta, fill=TEXT)
    y += 30

    # KDA / summary quick line from metrics is drawn in cards below; keep spacing consistent.
    y = content_top + header_height

    # ---- metrics ----
    if metrics:
        for index, metric in enumerate(metrics):
            col, row = index % metric_cols, index // metric_cols
            cell_x = content_x + col * (metric_cell_w + GAP)
            cell_y = y + row * (metric_cell_h + GAP)
            draw.rounded_rectangle((cell_x, cell_y, cell_x + metric_cell_w, cell_y + metric_cell_h),
                                   radius=8, fill=INSET, outline=BORDER, width=1)
            label = str(metric.get("label") or "")
            draw.text((cell_x + 12, cell_y + 11), _wrap(measure, label, f_metric_label,
                                                         metric_cell_w - 24)[0],
                      font=f_metric_label, fill=DIM)
            value_text = str(metric.get("text") if metric.get("text") is not None
                             else metric.get("value") if metric.get("value") is not None else "—")
            value_size = 22
            value_font = _font(value_size, bold=True)
            while value_size > 13 and draw.textlength(value_text, font=value_font) > metric_cell_w - 24:
                value_size -= 1
                value_font = _font(value_size, bold=True)
            draw.text((cell_x + 12, cell_y + 30), value_text, font=value_font, fill=STRONG)
            note = str(metric.get("note") or metric.get("unit") or "")
            if note:
                draw.text((cell_x + 12, cell_y + 60), note, font=f_metric_note, fill=DIM)
        y += metrics_height + section_gap

    # ---- highlights ----
    draw.text((content_x, y), "TOP HIGHLIGHT WINDOWS · 精彩时间窗", font=f_section, fill=DIM)
    y += 24
    if hl_layout:
        for index, (item, reason_lines, evidence_lines, row_h) in enumerate(hl_layout):
            row_y = y + index * 10 + sum(row[3] for row in hl_layout[:index])
            kind = item.get("kind") or "event"
            accent = _KIND_COLORS.get(kind, DIM)
            draw.rounded_rectangle((content_x, row_y, content_x + content_w, row_y + row_h),
                                   radius=8, fill=INSET, outline=BORDER, width=1)
            draw.rounded_rectangle((content_x, row_y, content_x + 5, row_y + row_h), radius=2, fill=accent)
            inner_x = content_x + 18
            start_label = item.get("start_label") or ""
            end_label = item.get("end_label") or ""
            time_text = (f"{start_label}–{end_label}" if end_label and end_label != start_label
                         else start_label or "—")
            rank = item.get("rank") or index + 1
            draw.text((inner_x, row_y + 10), f"#{rank}  {time_text}", font=f_hl_time, fill=accent)
            title = str(item.get("title") or "关键时段")
            draw.text((inner_x + 150, row_y + 8), title, font=f_hl_title, fill=STRONG)
            ty = row_y + 30
            for line in reason_lines:
                draw.text((inner_x, ty), line, font=f_body, fill=TEXT)
                ty += 20
            if evidence_lines and evidence_lines[0]:
                draw.text((inner_x, ty), evidence_lines[0], font=f_small, fill=DIM)
        y += highlights_height + section_gap
    else:
        draw.rounded_rectangle((content_x, y, content_x + content_w, y + 36),
                               radius=8, fill=INSET, outline=BORDER, width=1)
        draw.text((content_x + 12, y + 9), "缓存时间线没有可提取的关键事件或经济波动。",
                  font=f_body, fill=DIM)
        y += 36 + section_gap

    # ---- evidence / media ----
    box_h = evidence_box_h
    draw.rounded_rectangle((content_x, y, content_x + content_w, y + box_h),
                           radius=8, fill=INSET, outline=BORDER, width=1)
    ey = y + 10
    draw.text((content_x + 16, ey), "证据来源 / EVIDENCE IDS", font=f_small_bold, fill=DIM)
    ey += 20
    for line in evidence_wrapped:
        draw.text((content_x + 16, ey), line, font=f_evidence, fill=TEXT)
        ey += 18
    ey += 6
    for line in media_wrapped:
        draw.text((content_x + 16, ey), line, font=f_small, fill=GOLD)
        ey += 17
    for line in en_wrapped:
        draw.text((content_x + 16, ey), line, font=f_small, fill=DIM)
        ey += 17
    if limit_wrapped:
        ey += 4
        for line in limit_wrapped:
            draw.text((content_x + 16, ey), line, font=f_small, fill=DIM)
            ey += 17
    y += box_h + 18

    generated = header.get("generated_at") or ""
    footer = f"Reflow · 缓存时间线确定性提取 · 仅时间窗元数据，无视频片段 · {generated}"
    draw.text((content_x, y), footer, font=f_footer, fill=DIM)

    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
