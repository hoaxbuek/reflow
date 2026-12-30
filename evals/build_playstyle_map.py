"""把用户提供的 15 类“位置×英雄类型”示例名单解析为精确英雄 ID，生成 playstyle_archetypes.json。"""
from __future__ import annotations

import json
from pathlib import Path

from lol_agent.data_sources.cn.lcu import connect
from lol_agent.rag.aliases import resolve_alias

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "src" / "lol_agent" / "rag" / "playstyle_archetypes.json"

# (position, key, label, short_pos, 用户列出的英雄示例)
ARCHETYPE_SPECS = [
    ("TOP", "duelist", "单带决斗型", "top", ["剑姬", "武器", "青钢影", "诺手"]),
    ("TOP", "tank", "坦克开团型", "top", ["奥恩", "塞恩", "大树", "石头人"]),
    ("TOP", "ranged_global", "远程消耗/半图型", "top", ["凯南", "兰博", "杰斯", "慎", "潘森"]),
    ("JUNGLE", "gank", "节奏/抓人型", "jg", ["盲僧", "皇子", "蔚", "赵信"]),
    ("JUNGLE", "farm", "刷子/发育型", "jg", ["死歌", "男枪", "豹女", "莉莉娅"]),
    ("JUNGLE", "tank", "坦克/保护型", "jg", ["猪妹", "阿木木", "大树", "扎克"]),
    ("MIDDLE", "mage", "推线/控制法师", "mid", ["发条", "维克托", "辛德拉", "沙皇"]),
    ("MIDDLE", "assassin", "刺客/游走型", "mid", ["劫", "妖姬", "阿狸", "男刀"]),
    ("MIDDLE", "utility_roam", "功能/支援型", "mid", ["加里奥", "卡牌", "岩雀"]),
    ("BOTTOM", "lane_bully", "对线/压制型", "adc", ["女警", "卢锡安", "德莱文", "莎弥拉"]),
    ("BOTTOM", "hypercarry", "发育/大核型", "adc", ["金克丝", "厄斐琉斯", "泽丽", "老鼠"]),
    ("BOTTOM", "utility_poke", "功能/poke型", "adc", ["烬", "EZ", "寒冰", "赛娜"]),
    ("UTILITY", "engage", "硬辅/开团型", "sup", ["泰坦", "蕾欧娜", "牛头", "洛"]),
    ("UTILITY", "enchanter", "软辅/保护型", "sup", ["璐璐", "风女", "娜美", "米利欧"]),
    ("UTILITY", "mage_sup", "法辅/消耗型", "sup", ["泽拉斯", "婕拉", "拉克丝", "火男"]),
]


def build() -> dict:
    archetypes = []
    explicit: dict[str, dict[str, str]] = {}
    for pos, key, label, short_pos, names in ARCHETYPE_SPECS:
        ids = []
        for n in names:
            cid = resolve_alias(n, entity_type="champion")
            if cid is None:
                raise ValueError(f"外号表无法解析示例英雄：{pos} {label} -> {n}")
            if str(cid) in explicit.setdefault(pos, {}):
                raise ValueError(f"同位置重复示例英雄：{pos} {n}")
            explicit[pos][str(cid)] = key
            ids.append(cid)
        archetypes.append({
            "position": pos, "key": key, "label": label, "short_pos": short_pos,
            "examples": names, "example_ids": ids,
        })

    with connect(None) as client:
        summary = client.get_json("/lol-game-data/assets/v1/champion-summary.json")
    champion_roles = {
        str(c["id"]): list(c.get("roles") or [])
        for c in summary if isinstance(c, dict) and type(c.get("id")) is int
    }
    return {
        "version": 1,
        "source": "用户提供的位置×英雄类型示例名单（ID 经 game_aliases.json 解析）与 LCU champion-summary.json roles",
        "archetypes": archetypes,
        "explicit": explicit,
        "champion_roles": champion_roles,
    }


def main() -> int:
    payload = build()
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUT_PATH}：{len(payload['archetypes'])} 个类型画像")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
