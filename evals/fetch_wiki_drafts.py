"""Wiki 草稿抓取：把 LoL Wiki 的英雄页面原始 wikitext 存为待蒸馏草稿。

这是教学内容摄取管线的第一步（采集）：抓下来的 wikitext 包含技能交互、
隐藏机制、连招说明等 Wiki 独有内容，后续由 LLM 蒸馏成 mechanics 层条目
（人工审核后入库）。本脚本只做采集，不做生成。
"""
import argparse
import io
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "evals" / "wiki_drafts"
WIKI_RAW = "https://wiki.leagueoflegends.com/en-us/{en}?action=raw"


def fetch_wikitext(en: str) -> str:
    request = urllib.request.Request(
        WIKI_RAW.format(en=en), headers={"User-Agent": "reflow-ingest/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def clean_wikitext(text: str) -> str:
    """剥掉引用/注释/分类等与机制无关的噪音，保留正文与模板调用。"""
    text = re.sub(r"<references\s*/>.*?(==\s*References\s*==)?", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"\{\{(?!Ability|Skill|Champion)[^}]{0,80}\}\}", "", text)
    text = re.sub(r"\[\[Category:[^\]]*\]\]", "", text)
    return text.strip()


def main():
    parser = argparse.ArgumentParser(description="抓取 LoL Wiki 页面为待蒸馏草稿")
    parser.add_argument("champions", nargs="+", help="Data Dragon 英文 id，如 Darius Garen Fiora")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for en in args.champions:
        target = args.out / f"{en}.txt"
        try:
            text = clean_wikitext(fetch_wikitext(en))
        except Exception as exc:  # noqa: BLE001
            print(f"{en}: failed ({type(exc).__name__} {str(exc)[:80]})")
            continue
        io.open(target, "w", encoding="utf-8", newline="\n").write(text)
        print(f"{en}: {len(text):,} chars -> {target.name}")


if __name__ == "__main__":
    main()
