"""从本机 LCU 客户端静态表生成离线召唤师技能/技能急速符文表（基础冷却，不含实时施放状态）。"""
from __future__ import annotations

import json
from pathlib import Path

from lol_agent.data_sources.cn.lcu import connect

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "src" / "lol_agent" / "rag" / "summoner_spells.json"

# 8347 星界洞悉 tooltip 实测为“+18 召唤师技能急速 / +10 装备急速”，构建时强校验当前客户端数值未变。
_COSMIC_INSIGHT_ID = 8347
_COSMIC_INSIGHT_HASTE = 18


def build() -> dict:
    with connect(None) as client:
        spells_raw = client.get_json("/lol-game-data/assets/v1/summoner-spells.json")
        perks_raw = client.get_json("/lol-game-data/assets/v1/perks.json")

    spells = {}
    for row in spells_raw:
        if not isinstance(row, dict) or type(row.get("id")) is not int:
            continue
        sid = row["id"]
        name = str(row.get("name") or "").strip()
        cooldown = row.get("cooldown")
        # 静态表中混有内部占位条目（如 id=5 无冷却），跳过非可选技能；核心技能下方强校验必须齐全。
        if not name or type(cooldown) is not int or cooldown < 0:
            continue
        spells[str(sid)] = {"name": name, "cooldown": cooldown}
    required_ids = (1, 3, 4, 6, 7, 11, 12, 13, 14, 21, 32)
    missing = [i for i in required_ids if str(i) not in spells]
    if missing:
        raise ValueError(f"核心召唤师技能缺失：{missing}")

    perk_row = next((p for p in perks_raw if p.get("id") == _COSMIC_INSIGHT_ID), None)
    if not perk_row or str(_COSMIC_INSIGHT_HASTE) not in str(perk_row.get("tooltip", "")) \
            or "召唤师技能急速" not in str(perk_row.get("tooltip", "")):
        raise ValueError("星界洞悉符文数值与预期不符，请重新核对 tooltip")

    return {
        "version": 1,
        "source": "LCU 客户端静态 summoner-spells.json 与 perks.json（基础冷却/急速，非实时剩余 CD）",
        "spells": dict(sorted(spells.items(), key=lambda kv: int(kv[0]))),
        "runes": {str(_COSMIC_INSIGHT_ID): {"name": perk_row.get("name"), "summoner_haste": _COSMIC_INSIGHT_HASTE}},
    }


def main() -> int:
    payload = build()
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUT_PATH}：技能 {len(payload['spells'])} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
