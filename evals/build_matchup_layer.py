"""生成全量英雄对位矩阵：位置池由名册 CSV（OP.GG mainstream roles）权威驱动。

- 属性事实（攻击距离、职业标签、中文名）来自官方 Data Dragon（champion_meta.json）。
- 位置池从 lol_patch*_champion_roster.csv 的 mainstream_roles 读取（查漏补缺），不在本文件手工维护。
- 名册英文名为显示名（cho'gath / lee sin / wukong），统一归一化（小写去非字母数字）后匹配。
- 策略层按「近战/远程 × 近战/远程」组合出，加位置核对清单；镜像对局单独成条（仅匹配模式）。
- 无序对笔记 modes=["ranked","normal"]（文本对称，双向可用）；镜像笔记 modes=["normal"]。
- 笔记都带 champions 标签：只在标签全部命中本局双方英雄时可见，默认检索池不受影响。
- 幂等：每次运行删除全部 matchup/ 前缀笔记后整体重建。
"""
import argparse
import csv
import io
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / "src" / "lol_agent" / "rag" / "knowledge.json"
META = ROOT / "src" / "lol_agent" / "rag" / "champion_meta.json"
SOURCE = "Data Dragon 英雄属性 + 常识策略（约值非官方）"

MELEE_RANGE = 350
ROSTER_GLOB = "lol_patch*_champion_roster.csv"
ROLE_FLAG = {"TOP": "is_top", "JUNGLE": "is_jungle", "MIDDLE": "is_mid",
             "BOTTOM": "is_adc", "UTILITY": "is_support"}


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def load_position_pools(meta_by_en: dict[str, dict]) -> tuple[dict[str, list[dict]], list[str]]:
    """从名册 CSV 读取 mainstream_roles，返回 {position: [meta]}。"""
    rosters = sorted(ROOT.glob(ROSTER_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    if not (rosters):
        raise FileNotFoundError(f"未找到名册 CSV（{ROSTER_GLOB}）")
    pools: dict[str, list[dict]] = {pos: [] for pos in ROLE_FLAG}
    seen: dict[str, set[str]] = {pos: set() for pos in ROLE_FLAG}
    meta_by_key = {meta["key"]: meta for meta in meta_by_en.values()}
    with io.open(rosters[0], encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            # 名册显示名与 DD id 有差异（wukong vs MonkeyKing），用数字 champion_id 直连。
            try:
                meta = meta_by_key[int(row.get("champion_id") or 0)]
            except (KeyError, ValueError):
                continue
            for position, flag in ROLE_FLAG.items():
                if row.get(flag) == "是" and meta["key"] not in seen[position]:
                    seen[position].add(meta["key"])
                    pools[position].append(meta)
    return pools, []


POSITION_CHECK = {
    "TOP": "复盘先核对第 1-3 分钟等级差与换血回合。",
    "MIDDLE": "复盘先核对称线权与游走前后的中线损失。",
    "JUNGLE": "复盘先核对开野路线是否被打断与等级节奏。",
    "BOTTOM": "复盘先核对双人路 2v2 换血与辅助去向。",
    "UTILITY": "复盘先核对视野投入与控制技能的交换。",
}

STRATEGY = {
    ("近战", "近战"): "同为近战：换血胜负取决于关键技能命中与兵线仇恨，等级差是最直接的前期证据。",
    (
        "近战",
        "远程",
    ): (
        "对线处于射程劣势：硬上前先确认对方消耗技能是否在手，价值在推线后找短窗口或与打野联动；"
        "核对漏刀斜率与被压出经验区的时段。"
    ),
    (
        "远程",
        "近战",
    ): (
        "对线处于射程优势：把射程换成推线权、压刀与经验压制，警惕对方突进技能交出后的反打窗口；"
        "核对消耗有没有转化成推线与塔伤。"
    ),
    ("远程", "远程"): "同为远程：消耗方向、走位与推线权决定血线差；核对压线节奏与被 gank 风险的权衡，而不是单次命中。",
}


def attack_class(meta: dict) -> str:
    return "近战" if meta["attackrange"] <= MELEE_RANGE else "远程"


def tag_line(meta: dict) -> str:
    tags = "、".join({"Fighter": "战士", "Tank": "坦克", "Assassin": "刺客", "Mage": "法师",
                      "Marksman": "射手", "Support": "辅助"}.get(tag, tag) for tag in meta["tags"])
    return f"{tags}·攻击距离 {meta['attackrange']}"


def pair_text(a: dict, b: dict, position: str) -> str:
    class_a, class_b = attack_class(a), attack_class(b)
    parts = [f"{a['name']}（{tag_line(a)}）对 {b['name']}（{tag_line(b)}）。"]
    parts.append(STRATEGY[(class_a, class_b)])
    if class_a != class_b:
        ranged, gap = (
            (a, b["attackrange"] - a["attackrange"]) if class_a == "远程" else (b, a["attackrange"] - b["attackrange"])
        )
        parts.append(f"射程差约 {gap} 码，{ranged['name']} 掌握先手消耗权。")
    parts.append(POSITION_CHECK[position])
    parts.append("属性来自官方 Data Dragon，策略为常识整理（约值非官方）。")
    return "".join(parts)


def mirror_text(meta: dict) -> str:
    return (f"镜像对局：{meta['name']} 内战。没有英雄属性差异可依赖，胜负取决于技能命中率、兵线处理与"
            f"回城时机；复盘以双方同数据的差异（补刀、等级、换血结果）作对照，而不是归因于英雄强弱。"
            f"属性来自官方 Data Dragon。")


def build(knowledge_path: Path = KNOWLEDGE, meta_path: Path = META) -> dict:
    meta_payload = json.loads(meta_path.read_text("utf-8"))
    champions = meta_payload["champions"]
    by_en = {meta["en"].lower(): {**meta, "key": int(key)} for key, meta in champions.items()}

    pools, skipped = load_position_pools(by_en)

    items = json.loads(knowledge_path.read_text("utf-8"))
    out = [item for item in items if not item["id"].startswith("matchup/")]

    def note(ident, title, text, keywords, modes, champions):
        if not ("\n" not in text and len(text) <= 360):
            raise ValueError(f"note text too long: {ident} ({len(text)})")
        return {"id": ident, "patch": "general", "title": title, "source": SOURCE,
                "text": text, "keywords": keywords, "champions": list(champions),
                "positions": None, "modes": list(modes)}

    generated = 0
    seen_mirrors = set()
    for position in sorted(pools):
        metas = pools[position]
        for i, a in enumerate(metas):
            for b in metas[i + 1:]:
                key_a, key_b = a["key"], b["key"]
                ident = f"matchup/{position}/{min(key_a, key_b)}-vs-{max(key_a, key_b)}"
                out.append(note(
                    ident, f"{a['name']} 对 {b['name']} 对位参照",
                    pair_text(a, b, position),
                    [a["name"], b["name"], f"{position}对位"],
                    ["ranked", "normal"], [key_a, key_b]))
                generated += 1
        for meta in metas:
            if meta["key"] in seen_mirrors:
                continue
            seen_mirrors.add(meta["key"])
            ident = f"matchup/{position}/mirror-{meta['key']}"
            out.append(note(
                ident, f"{meta['name']} 镜像对局",
                mirror_text(meta), [meta["name"], "镜像对局"],
                ["normal"], [meta["key"]]))
            generated += 1

    ids = [r["id"] for r in out]
    if not (len(ids) == len(set(ids))):
        raise ValueError("duplicate output IDs")
    matchup_notes = [r for r in out if r["id"].startswith("matchup/")]
    for note in matchup_notes:
        if not (note["champions"]):
            raise ValueError(note["id"])
        if not (note["keywords"] and all(len(k) >= 2 for k in note["keywords"])):
            raise ValueError(note["id"])
    text = "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in out) + "\n]\n"
    knowledge_path.write_text(text, "utf-8", newline="\n")
    covered = {int(c) for r in matchup_notes for c in r["champions"]}
    uncovered = sorted(meta["name"] for key, meta in champions.items() if int(key) not in covered)
    return {"total": len(out), "generated": generated, "covered": len(covered),
            "uncovered": uncovered, "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(description="生成全量英雄对位矩阵（位置池由名册 CSV 驱动）")
    parser.add_argument("--file", type=Path, default=KNOWLEDGE)
    args = parser.parse_args()
    result = build(args.file)
    print(f"matchup layer: generated={result['generated']}, covered champions={result['covered']}/173")
    if result["skipped"]:
        print("skipped (unknown id):", result["skipped"])
    if result["uncovered"]:
        print("uncovered champions:", result["uncovered"])
    print(f"total notes: {result['total']}")


if __name__ == "__main__":
    main()
