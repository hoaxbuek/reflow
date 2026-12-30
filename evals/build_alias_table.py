"""构建游戏内实体外号总表：src/lol_agent/rag/game_aliases.json。

覆盖六类实体：champion（英雄外号/简称/异写）、monster（野区野怪与史诗资源）、item（装备）、
spell（召唤师技能）、rune（符文）、mode（游戏模式外号，仅查表用，不参与模式路由）。

规则：
1. 所有数字 ID 从本机 LCU 当前静态 JSON 解析（装备取 4 位标准 ID、召唤师技能取标准 <100 ID、
   符文必须在当前 perks.json 中存在——已移除的相位猛冲/完美时机等绝不硬挂 ID）；野怪与模式无商店数字 ID，用稳定英文标识。
2. 同类别内别名绝不重复指向不同实体；跨类别同名（如「石头人」既是墨菲特外号又是石甲虫野怪叫法）
   允许并存，查询时按 type 区分。
3. 只有明确无歧义的外号默认开启自动检索扩展 expand=True；「治疗」「护盾」「蛤蟆」等日常词/歧义词
   仅支持显式查表（expand=False）。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "src" / "lol_agent" / "rag" / "game_aliases.json"

SOURCES = [
    "https://www.9game.cn/news/9564777.html",
    "https://www.bulexiu.com/n/5449.html",
    "https://m.52fuqing.com/newsshow-323225.html",
    "https://kknews.cc/zh-cn/game/gvmly88.html",
    "https://m.ledouwan.com/news/21388.html",
    "https://baike.baidu.com/item/%E9%87%8E%E6%80%AA/22274226",
    "https://zhidao.baidu.com/question/276204244958542125.html",
    "https://www.taptap.cn/moment/306546291976963661",
]

BLOCKED_NICKNAMES = {"球女", "刀锋"}

# 英雄外号：键为 LCU champion-summary.json 的英文 alias。
NICKNAMES_BY_ALIAS = {
    "Annie": ["火女"], "Olaf": ["疯狗"], "Galio": ["石像鬼"], "TwistedFate": ["卡牌"],
    "XinZhao": ["菊花信", "德邦"], "Urgot": ["螃蟹"], "Leblanc": ["妖姬", "幺鸡"],
    "Vladimir": ["吸血鬼"], "FiddleSticks": ["稻草人"], "Kayle": ["天使"],
    "MasterYi": ["剑圣", "易大师"], "Alistar": ["牛头", "老牛"], "Ryze": ["光头", "流浪", "流浪法师"],
    "Sion": ["老司机", "塞恩"], "Sivir": ["轮子妈"], "Soraka": ["奶妈", "星妈"], "Teemo": ["提百万"],
    "Tristana": ["小炮", "炮娘"], "Warwick": ["狼人"], "Nunu": ["雪人", "努努"],
    "MissFortune": ["女枪", "好运姐", "赏金", "MF"], "Ashe": ["寒冰", "冰弓"],
    "Tryndamere": ["蛮王", "蛮子", "蛮三刀"], "Jax": ["武器"], "Morgana": ["黑天使", "堕天使"],
    "Zilean": ["时光老头", "时光"], "Singed": ["炼金"], "Evelynn": ["寡妇", "寡妇制造者"],
    "Twitch": ["老鼠", "耗子"], "Karthus": ["死歌", "死哥"], "Chogath": ["大虫子", "虫子"],
    "Amumu": ["木木", "木乃伊"], "Rammus": ["龙龟", "乌龟"], "Anivia": ["冰鸟", "凤凰"],
    "Shaco": ["小丑"], "DrMundo": ["蒙多"], "Sona": ["琴女", "琴妈"], "Kassadin": ["凯撒丁"],
    "Irelia": ["刀妹", "女刀", "女刀锋"], "Janna": ["风女"], "Gangplank": ["船长"],
    "Corki": ["飞机", "灰机"], "Karma": ["扇子妈"], "Taric": ["宝石"], "Veigar": ["小法"],
    "Trundle": ["巨魔"], "Swain": ["乌鸦"], "Caitlyn": ["女警"], "Blitzcrank": ["机器人"],
    "Malphite": ["石头人"], "Katarina": ["卡特", "不详"], "Nocturne": ["梦魇", "梦魔", "NOC"],
    "Maokai": ["大树", "树人"], "Renekton": ["鳄鱼"], "JarvanIV": ["皇子", "嘉文", "四阿哥"],
    "Elise": ["蜘蛛"], "Orianna": ["发条", "奥利安娜"], "MonkeyKing": ["猴子", "猴哥", "悟空"],
    "Brand": ["火男", "火人"], "LeeSin": ["瞎子"], "Vayne": ["VN", "维恩"],
    "Cassiopeia": ["蛇女", "卡西奥佩亚"], "Skarner": ["蝎子"], "Heimerdinger": ["大头"],
    "Nasus": ["狗头"], "Nidalee": ["豹女"], "Pantheon": ["斯巴达"], "Ezreal": ["EZ"],
    "Mordekaiser": ["铁男", "金属大师"], "Yorick": ["掘墓"], "Akali": ["AKL"],
    "Kennen": ["电耗子", "电老鼠"], "Garen": ["大宝剑", "草丛伦"], "Leona": ["日女", "女坦"],
    "Malzahar": ["蚂蚱", "马尔扎哈"], "Talon": ["男刀"], "Riven": ["瑞文"], "KogMaw": ["大嘴"],
    "Lux": ["光辉", "lux"], "Xerath": ["三炮"], "Shyvana": ["龙女"], "Ahri": ["狐狸"],
    "Graves": ["男枪"], "Fizz": ["小鱼人", "鱼人"], "Volibear": ["狗熊"], "Rengar": ["狮子狗"],
    "Varus": ["维鲁斯"], "Nautilus": ["泰坦"], "Viktor": ["三只手"], "Sejuani": ["猪妹", "猪女"],
    "Fiora": ["剑姬"], "Ziggs": ["炸弹人"], "Hecarim": ["人马"], "Khazix": ["螳螂"],
    "Darius": ["诺手", "诺克"], "Jayce": ["杰西"], "Lissandra": ["冰女"], "Diana": ["皎月", "戴安娜"],
    "AurelionSol": ["龙王"], "Jhin": ["烬"], "Kindred": ["千钰"], "Jinx": ["金克斯"],
    "Viego": ["佛爷", "佛爷戈"], "Senna": ["塞纳"], "Lucian": ["奥巴马", "卢仙"],
    "Zed": ["劫"], "Qiyana": ["琪亚娜"], "Vi": ["蔚"], "Aatrox": ["剑魔"], "Nami": ["人鱼"],
    "Azir": ["黄鸡", "沙皇"], "Yuumi": ["猫咪"], "Samira": ["莎米拉"], "Thresh": ["典狱长"],
    "VelKoz": ["大眼"], "Hwei": ["慧"],
    "Illaoi": ["触手妈", "章鱼妈"], "RekSai": ["挖掘机"], "Kalista": ["滑板鞋"],
    "Rakan": ["洛"], "Xayah": ["霞"], "Ornn": ["山羊"], "Sylas": ["偷男"],
    "Aphelios": ["无E凡", "月男"], "Pyke": ["水鬼"], "Yasuo": ["风男", "快乐风男", "托儿索"],
    "Camille": ["卡米尔"], "Renata": ["烈娜塔"], "Ambessa": ["安倍萨", "狼母"],
    "Lillia": ["小鹿"], "Smolder": ["小火龙"],
}

# 野区野怪与史诗资源：无商店数字 ID，id 用稳定英文标识，name 用官方中文名（已交叉核对百科）。
MONSTER_ENTRIES = [
    {"key": "red_brambleback", "name": "绯红印记树怪", "aliases": ["红buff", "红霸符"]},
    {"key": "blue_sentinel", "name": "苍蓝雕文魔像", "aliases": ["蓝buff", "蓝霸符"]},
    {"key": "gromp", "name": "魔沼蛙", "aliases": ["蛤蟆", "癞蛤蟆"]},
    {"key": "murk_wolves", "name": "暗影狼", "aliases": ["三狼", "狼群", "3w"]},
    {"key": "raptor_camp", "name": "深红锋喙鸟", "aliases": ["F6", "六鸟", "F4"]},
    {"key": "krug_camp", "name": "远古石甲虫", "aliases": ["石甲虫", "石头", "石头人"]},
    {"key": "rift_scuttler", "name": "峡谷迅捷蟹", "aliases": ["河蟹", "河道蟹", "迅捷蟹", "河道迅捷蟹"]},
    {"key": "baron_nashor", "name": "纳什男爵", "aliases": ["大龙", "男爵", "纳什", "baron"]},
    {"key": "rift_herald", "name": "峡谷先锋", "aliases": ["先锋"]},
    {"key": "void_grubs", "name": "虚空巢虫", "aliases": ["巢虫", "潮虫"]},
    {"key": "elder_dragon", "name": "远古巨龙", "aliases": ["远古龙", "老龙"]},
    {"key": "elemental_drake", "name": "元素亚龙", "aliases": ["小龙"]},
    {"key": "infernal_drake", "name": "炼狱亚龙", "aliases": ["火龙"]},
    {"key": "ocean_drake", "name": "海洋亚龙", "aliases": ["水龙"]},
    {"key": "mountain_drake", "name": "山脉亚龙", "aliases": ["土龙"]},
    {"key": "cloud_drake", "name": "云端亚龙", "aliases": ["风龙"]},
]

# 装备外号：键为当前 LCU items.json 的官方 name（不要用过期改名旧名，旧叫法放 aliases）。
ITEM_ALIASES_BY_NAME = {
    "鬼索的狂暴之刃": ["羊刀"],
    "无尽之刃": ["无尽"],
    "破败王者之刃": ["破败"],
    "黑色切割者": ["黑切"],
    "冰霜之心": ["冰心"],
    "狂徒铠甲": ["狂徒"],
    "荆棘之甲": ["反甲"],
    "兰顿之兆": ["蓝盾", "兰顿"],
    "日炎圣盾": ["日炎", "日炎斗篷"],
    "灭世者的死亡之帽": ["帽子", "大帽"],
    "虚空之杖": ["法穿棒"],
    "法师之靴": ["法穿鞋"],
    "铁板靴": ["布甲鞋", "护甲鞋"],
    "水银之靴": ["水银鞋"],
    "狂战士胫甲": ["攻速鞋"],
    "明朗之靴": ["CD鞋", "冷却鞋"],
    "轻灵之靴": ["三速鞋"],
    "疾行之靴": ["五速鞋"],
    "卢登的回声": ["卢登"],
    "兰德里的折磨": ["大面具", "兰德里"],
    "冰脉护手": ["冰拳"],
    "中娅沙漏": ["金身", "中亚", "中亚沙漏"],
    "女妖面纱": ["女妖"],
    "三相之力": ["三项", "三相"],
    "幽梦之灵": ["幽梦"],
    "最后的轻语": ["轻语"],
    "多米尼克领主的致意": ["大轻语", "多米尼克"],
    "凡性的提醒": ["凡性"],
    "夺萃之镰": ["吸蓝刀"],
    "幻影之舞": ["绿叉"],
    "狂热": ["黄叉"],
    "斯塔缇克电刃": ["电刀"],
    "疾射火炮": ["火炮"],
    "斯特拉克的挑战护手": ["血手"],
    "死亡之舞": ["死舞"],
    "守护天使": ["复活甲"],
    "水银饰带": ["水银"],
    "水银弯刀": ["水银刀"],
    "钢铁烈阳之匣": ["鸟盾"],
    "炽热香炉": ["香炉"],
    "米凯尔的祝福": ["坩埚", "米凯尔"],
    "海克斯科技火箭腰带": ["推推棒", "火箭腰带"],
    "时光之杖": ["时光杖"],
    "纳什之牙": ["纳什牙"],
    "海克斯科技枪刃": ["科技枪"],
    "饮血剑": ["饮血"],
    "不朽盾弓": ["盾弓"],
    "海妖杀手": ["海妖"],
    "魔切": [],
    "黯影阔剑": ["排眼刀"],
    "巨蛇之牙": ["蛇牙"],
    "梅贾的窃魂卷": ["杀人书"],
    "黑暗封印": ["杀人戒"],
    "探索者的护臂": ["小护臂"],
    "棘刺背心": ["小反甲"],
    "振奋盔甲": ["振奋"],
    "骑士之誓": ["骑士"],
    "基克的聚合": ["基克"],
    "海克斯饮魔刀": ["饮魔刀"],
    "玛莫提乌斯之噬": ["大饮魔刀"],
    "贪欲九头蛇": ["贪欲"],
    "巨型九头蛇": ["巨九"],
}

# 装备外号里词面太泛（易撞日常表述）不开自动检索扩展，但支持显式查表。
ITEM_NO_AUTO_EXPAND = {"水银", "凡性", "兰德里", "骑士", "饮血", "火炮"}

SPELL_ALIASES_BY_NAME = {
    "引燃": (["点燃"], True),
    "幽灵疾步": (["疾跑"], True),
    "传送": (["TP"], True),
    "治疗术": (["治疗"], False),
    "屏障": (["护盾"], False),
    "闪现": ([], True),
    "净化": ([], True),
    "虚弱": ([], True),
    "惩戒": ([], True),
}

RUNE_ALIASES_BY_NAME = {
    "电刑": ["雷霆"],
    "奥术彗星": ["彗星"],
    "召唤：艾黎": ["艾黎"],
    "不灭之握": ["不灭"],
    "行窃预兆": ["偷钱", "行窃"],
    "神奇之鞋": ["免费鞋"],
    "海克斯科技闪现罗网": ["海克斯闪现"],
    "饼干配送": ["饼干"],
    "法力流系带": ["系带", "法力流"],
    "传说：欢欣": ["欢欣"],
    "传说：血统": ["血统"],
    "眼球收集器": ["眼球"],
    "骸骨镀层": ["骸骨"],
    "护盾猛击": ["盾击"],
    "丛刃": [], "征服者": [], "致命节奏": [], "强攻": [], "迅捷步法": [], "余震": [],
    "凯旋": [], "先攻": [],
}

MODE_ENTRIES = [
    {"key": "aram", "name": "极地大乱斗", "aliases": ["大乱斗"]},
    {"key": "urf", "name": "无限火力", "aliases": []},
    {"key": "arena", "name": "斗魂竞技场", "aliases": ["斗魂", "竞技场"]},
    {"key": "tft", "name": "云顶之弈", "aliases": ["云顶", "下棋"]},
]


def _resolve_standard_item(official_name: str, items: list[dict]) -> dict:
    matches = [it for it in items if it.get("name") == official_name
               and isinstance(it.get("id"), int) and 1000 <= it["id"] < 10000]
    if not matches:
        raise ValueError(f"装备官方名在 LCU items.json 标准 ID 段不存在（名字已过期或拼错）：{official_name!r}")
    matches.sort(key=lambda it: (not bool(it.get("inStore")), it["id"]))
    return matches[0]


def _resolve_canonical_spell(official_name: str, spells: list[dict]) -> dict:
    matches = [s for s in spells if s.get("name") == official_name
               and isinstance(s.get("id"), int) and 1 <= s["id"] < 100]
    if not matches:
        raise ValueError(f"召唤师技能官方名在标准 ID 段不存在：{official_name!r}")
    matches.sort(key=lambda s: s["id"])
    return matches[0]


def build_table(lcu_data: dict, roster_payload: dict) -> dict:
    lcu_champs = lcu_data.get("champions") or []
    items = lcu_data.get("items") or []
    spells = lcu_data.get("spells") or []
    perks = lcu_data.get("perks") or []

    alias_to_lcu_cid = {c["alias"].lower(): int(c["id"]) for c in lcu_champs
                        if isinstance(c, dict) and c.get("alias") and c.get("id")}
    lcu_by_id = {int(c["id"]): c for c in lcu_champs if isinstance(c, dict) and c.get("id")}

    entries: list[dict] = []
    # 1. champion
    official_champ_names = {}
    for cid_str, meta in (roster_payload.get("champions") or {}).items():
        cid = int(cid_str)
        official_champ_names[cid] = {meta.get("name"), meta.get("hero_name")}
    champ_by_cid: dict[int, set[str]] = {cid: set() for cid in official_champ_names}
    for alias_key, names in NICKNAMES_BY_ALIAS.items():
        cid = alias_to_lcu_cid.get(alias_key.lower())
        if cid is None or cid not in champ_by_cid:
            raise ValueError(f"英雄外号键 {alias_key} 未匹配到正式英雄")
        for raw in names:
            name = (raw or "").strip()
            if not name or name in BLOCKED_NICKNAMES:
                raise ValueError(f"英雄外号含空值或黑名单词：{name!r}")
            if name not in official_champ_names[cid]:
                champ_by_cid[cid].add(name)
    roster_map = roster_payload["champions"]
    for cid in sorted(champ_by_cid):
        meta = roster_map[str(cid)]
        lc = lcu_by_id.get(cid) or {}
        entries.append({
            "type": "champion", "id": cid, "name": meta["name"], "hero_name": meta.get("hero_name", ""),
            "en": meta.get("en", "") or lc.get("alias", ""),
            "aliases": sorted(champ_by_cid[cid], key=lambda s: (len(s), s)),
        })

    # 2. monster（不自动做检索扩展，避免「小龙/河蟹」等本身已高频的词改写检索基线）
    for m in MONSTER_ENTRIES:
        entries.append({"type": "monster", "id": m["key"], "name": m["name"],
                        "aliases": sorted(set(m["aliases"])), "expand": False})

    # 3. item
    for official_name, names in ITEM_ALIASES_BY_NAME.items():
        it = _resolve_standard_item(official_name, items)
        clean_names = [n.strip() for n in names]
        expand = official_name not in ITEM_NO_AUTO_EXPAND
        entries.append({"type": "item", "id": it["id"], "name": official_name,
                        "in_store": bool(it.get("inStore")), "aliases": sorted(set(clean_names)),
                        "expand": bool(expand and clean_names)})

    # 4. spell
    for official_name, (names, expand) in SPELL_ALIASES_BY_NAME.items():
        s = _resolve_canonical_spell(official_name, spells)
        entries.append({"type": "spell", "id": s["id"], "name": official_name,
                        "aliases": sorted(set(names)), "expand": bool(expand and names)})

    # 5. rune（必须在当前 LCU perks.json 里存在）
    perk_names = {p["name"] for p in perks if isinstance(p, dict) and p.get("name")}
    perk_id_by_name = {}
    for p in perks:
        if isinstance(p, dict) and p.get("name") and isinstance(p.get("id"), int):
            # 同一符文若有多个内部 ID 记录，取第一个稳定值
            perk_id_by_name.setdefault(p["name"], p["id"])
    for official_name, names in RUNE_ALIASES_BY_NAME.items():
        if official_name not in perk_names:
            raise ValueError(f"符文 {official_name!r} 不在当前 LCU perks.json 中（可能已移除/改名）")
        entries.append({"type": "rune", "id": perk_id_by_name[official_name], "name": official_name,
                        "aliases": sorted(set(names)), "expand": False})

    # 6. mode（只查表，不接模式路由）
    for m in MODE_ENTRIES:
        entries.append({"type": "mode", "id": m["key"], "name": m["name"],
                        "aliases": sorted(set(m["aliases"])), "expand": False})

    # 审计 A：同类别内「别名」不得跨实体重名；「别名」也不得撞同类别其他实体的官方名（本实体的 name 除外）。
    alias_owner = {}
    official_names_by_type = defaultdict(dict)
    for e in entries:
        t = e["type"]
        for official in ([e["name"], e.get("hero_name")] if t == "champion" else [e["name"]]):
            if official:
                official_names_by_type[t][official.lower()] = e["id"]
    for e in entries:
        t = e["type"]
        own_names = {e["name"].lower()}
        if t == "champion" and e.get("hero_name"):
            own_names.add(e["hero_name"].lower())
        for a in e["aliases"]:
            norm = a.lower()
            if norm in own_names:
                raise ValueError(f"别名与自身官方名重复：{e['type']} {e['name']} -> {a}")
            if norm in official_names_by_type[t]:
                owner_id = official_names_by_type[t][norm]
                raise ValueError(f"别名 {a!r} 撞了同类别另一实体官方名 ID {owner_id!r}")
            key = (t, norm)
            if key in alias_owner and alias_owner[key] != e["id"]:
                raise ValueError(f"同类别 {t} 内外号重名：{a!r} 同时指向 {alias_owner[key]} 与 {e['id']}")
            alias_owner[key] = e["id"]

    # 审计 B：英雄/野怪/符文/召唤技能的外号不得完整等于在架商店装备全名。
    store_item_names = {it["name"].strip().lower() for it in items if it.get("inStore") and it.get("name")}
    for e in entries:
        if e["type"] == "item":
            continue
        for a in e["aliases"]:
            if a.lower() in store_item_names:
                raise ValueError(f"外号 {a!r} 与在架装备全名完全相同（{e['type']} {e['name']}）")

    return {"version": "2026-12-27", "sources": list(SOURCES), "entries": entries}


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from lol_agent.data_sources.cn.lcu import connect

    with connect() as client:
        lcu_data = {
            "champions": client.http.get("/lol-game-data/assets/v1/champion-summary.json").json(),
            "items": client.http.get("/lol-game-data/assets/v1/items.json").json(),
            "spells": client.http.get("/lol-game-data/assets/v1/summoner-spells.json").json(),
            "perks": client.http.get("/lol-game-data/assets/v1/perks.json").json(),
        }
    roster_payload = json.loads(
        (ROOT / "src" / "lol_agent" / "rag" / "champion_names.json").read_text("utf-8"))
    table = build_table(lcu_data, roster_payload)
    OUT_PATH.write_text(json.dumps(table, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    # 旧的两类分表合并为单一总表后清理，防双份数据源。
    old_champ_file = OUT_PATH.with_name("champion_aliases.json")
    if old_champ_file.exists():
        old_champ_file.unlink()

    counts = defaultdict(int)
    aliases_total = 0
    for e in table["entries"]:
        counts[e["type"]] += 1
        aliases_total += len(e["aliases"])
    summary = ", ".join(f"{k}={counts[k]}" for k in sorted(counts))
    print(f"已生成 {OUT_PATH.name}：{summary}；外号/简称合计 {aliases_total} 条；审计全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
