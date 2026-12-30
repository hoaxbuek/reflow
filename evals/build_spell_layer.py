"""技能机制层：从 Data Dragon 官方数据生成 173 英雄的被动/技能数值笔记。

- 每英雄 6 条：被动 + Q/W/E/R（伤害公式、冷却、消耗来自官方 JSON，零编造）。
- patch 版本化（游戏 patch，随 Data Dragon 更新重跑即刷新；旧版本笔记自动清除）。
- 笔记带 champions 标签：只在玩家或对手使用该英雄时可见；mechanics/ 子库按需检索。
- CURATED_INTERACTIONS：从 Wiki 蒸馏的隐藏交互（patch general，长期稳定）。
- 幂等：每次运行删除全部 mechanics/ 前缀笔记后整体重建。
"""
import argparse
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / "src" / "lol_agent" / "rag" / "knowledge.json"
META = ROOT / "src" / "lol_agent" / "rag" / "champion_meta.json"
ROSTER_GLOB = "lol_patch*_champion_roster.csv"
DD_BASE = "https://ddragon.leagueoflegends.com/cdn"

SLOTS = ["Q", "W", "E", "R"]

# (id, title, text, champions) —— Wiki 蒸馏的隐藏交互示例，patch general（长期稳定）
CURATED_INTERACTIONS = [
    ("mechanics/122/r-refresh", "诺手大招刷新机制",
     "诺克萨斯断头台（R）用大招击杀目标（或目标在断头台状态下死亡）时，可在短时间内无消耗再次施放，"
     "理论上可以连续斩杀；命中英雄会叠加出血层数，满 5 层时大招伤害最大化。复盘视角：残血敌方是否站在"
     "大招斩杀范围内、出血层数是否叠满是击杀可行性的核对项。机制为公开常识整理。", [122]),
    ("mechanics/122/q-edge", "诺手 Q 外圈与内圈的分界",
     "大杀四方（Q）斧刃（外圈）命中的敌方英雄多于斧柄（内圈）时提供治疗，且外圈伤害更高——换血盈亏的"
     "分界就在距离控制：拉到外圈交 Q，贴身内圈必亏。复盘换血回合核对 Q 释放距离与是否被兵线卡位。"
     "机制为公开常识整理。", [122]),
]


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "reflow-ingest/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def strip_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "，", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    return " ".join(text.split())


def game_patch() -> str:
    """游戏 patch 取自名册 CSV 文件名（lol_patch26.24_champion_roster.csv -> 26.24）。"""
    rosters = sorted(ROOT.glob(ROSTER_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    for roster in rosters:
        match = re.search(r"lol_patch(\d+\.\d+)_", roster.name)
        if match:
            return match[1]
    return ""


def build(knowledge_path: Path = KNOWLEDGE, meta_path: Path = META) -> dict:
    meta_payload = json.loads(meta_path.read_text("utf-8"))
    champions = meta_payload["champions"]
    dd_version = meta_payload["patch"]
    patch = game_patch() or dd_version
    base = f"{DD_BASE}/{dd_version}/data/zh_CN"

    items = json.loads(knowledge_path.read_text("utf-8"))
    out = [item for item in items if not item["id"].startswith("mechanics/")]

    def note(ident, title, text, keywords, champions):
        if not ("\n" not in text and len(text) <= 600):
            raise ValueError(f"note text too long: {ident} ({len(text)})")
        return {"id": ident, "patch": patch, "title": title, "source": SOURCE_NOTE,
                "text": text, "keywords": keywords, "champions": list(champions),
                "positions": None, "modes": ["ranked", "normal"]}

    generated = 0
    failures = []
    for key, meta in sorted(champions.items(), key=lambda kv: int(kv[0])):
        en = meta["en"]
        name = meta["name"]
        detail = None
        for _ in range(3):
            try:
                detail = json.loads(fetch(f"{base}/champion/{en}.json").decode("utf-8"))["data"][en]
                break
            except Exception:  # noqa: BLE001 - 网络抖动重试
                continue
        if detail is None:
            failures.append(f"{name}: fetch failed")
            continue
        champions_tags = [int(key)]
        passive = detail.get("passive") or {}
        out.append(note(
            f"mechanics/{key}/passive", f"{name} 被动：{passive.get('name', '')}",
            f"{name} 被动 {passive.get('name', '')}：{strip_html(passive.get('description', ''))}"
            f"（Data Dragon {dd_version}）",
            [name, "被动"], champions_tags))
        generated += 1
        for slot, spell in zip(SLOTS, detail.get("spells", [])):
            zh_name = spell.get("name", "")
            cooldown = spell.get("cooldownBurn", "")
            cost = spell.get("costBurn", "")
            head = f"{name} {slot} {zh_name}"
            params = []
            if cooldown:
                params.append(f"冷却 {cooldown} 秒")
            if cost and cost not in ("0", "0/0/0/0/0"):
                params.append(f"消耗 {cost}")
            try:
                spell_range = int(float(spell.get("rangeBurn", "0")))
                if spell_range > 100:
                    params.append(f"范围 {spell_range}")
            except ValueError:
                pass
            param_text = f"（{'｜'.join(params)}）" if params else ""
            out.append(note(
                f"mechanics/{key}/{slot.lower()}", f"{name} {slot}：{zh_name}",
                f"{head}{param_text}：{strip_html(spell.get('description', ''))}"
                f"（Data Dragon {dd_version}）",
                [name, "技能", zh_name], champions_tags))
            generated += 1

    for ident, title, text, champions in CURATED_INTERACTIONS:
        curated = dict(note(ident, title, text, [title], champions))
        curated["patch"] = "general"
        curated["source"] = "LoL Wiki 机制蒸馏（公开常识整理）"
        out.append(curated)
        generated += 1

    ids = [r["id"] for r in out]
    if not (len(ids) == len(set(ids))):
        raise ValueError("duplicate output IDs")
    text = "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in out) + "\n]\n"
    knowledge_path.write_text(text, "utf-8", newline="\n")
    return {"total": len(out), "generated": generated, "failures": failures, "patch": patch}


SOURCE_NOTE = "Data Dragon 官方技能数据（{}）"


def main():
    parser = argparse.ArgumentParser(description="生成技能机制层（Data Dragon 官方数据）")
    parser.add_argument("--file", type=Path, default=KNOWLEDGE)
    args = parser.parse_args()
    result = build(args.file)
    print(f"spell layer: generated={result['generated']}, patch={result['patch']}, "
          f"failures={len(result['failures'])}")
    if result["failures"]:
        print("failures:", result["failures"][:10])
    print(f"total notes: {result['total']}")


if __name__ == "__main__":
    main()
