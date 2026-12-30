"""汇总写入 ref/macro/ 独立方法论子库：
原 6 篇上单基础 + 位置×类型画像 15 篇 + 位置×阶段 5 篇 + 阶段账 3 篇 + 错位信号 1 篇。

全部以 ref/macro/ 前缀隔离，不进入常规检索池；仅在显式 collection="macro" 或按 ID 精确匹配时使用。
"""
from __future__ import annotations

import json
from pathlib import Path

from evals.build_playstyle_map import ARCHETYPE_SPECS
from evals.build_top_macro_notes import NOTES as TOP_BASE_NOTES
from lol_agent.rag.retrieval import Note

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_PATH = ROOT / "src" / "lol_agent" / "rag" / "knowledge.json"
SOURCE = "位置×英雄类型×时间阶段宏观方法论（用户提供，通用经验非本局实录）"

# 与用户给出的 15 类四维度原文一一对应（线权/节奏与经济、风险与视野、支援与换算、中后期定位）
ARCHETYPE_BODIES = {
    ("TOP", "duelist"): (
        "爱用慢推攒大波兵卡对线、逼单挑或吃镀层；回城前必须把线撞进去，否则单挑优势会被经济抹平。",
        "压线深时必须靠河道眼/草眼看打野动向；被多人抓时优先拉扯反打或放塔，别送赏金。",
        "TP 容错最低，除非能稳拿龙/大龙或反打双杀，否则优先换一塔/边线压力。",
        "带线逼出 1–2 人回防；有人来单挑就推，多人包夹就撤，给队友创造人数差。",
    ),
    ("TOP", "tank"): (
        "前期不强求极限控线，稳吃经验与关键补刀即可；防御散件成型后敢用兵线换血。",
        "防越塔靠留技能和血量，但中后期比战士更能扛住“吃一波线再走”的代价。",
        "TP 权重高，哪怕亏一点兵，只要能保住团战/控龙往往算赚。",
        "先清线过河道再靠拢团队；找先手、卡视野绕后或反手吃控制。",
    ),
    ("TOP", "ranged_global"): (
        "远程靠推线换河道视野与压塔；半图型支援前尽量先推线，否则每次飞走都会亏双层镀层。",
        "远程缺位移时极怕被打野绕后，线权是护盾也是靶子。",
        "远程偏重“推线 → 半拍空档控图”；半图型看准反打/留人再飞，别飞完团输线还炸。",
        "远程打 poke/拉扯与侧翼进场；半图型盯边线与开团/保核双线。",
    ),
    ("JUNGLE", "gank"): (
        "不追求死板全刷，常通过 3 营速抓、入侵或抢河蟹制造前期优势；一旦刷慢又没抓成，会迅速掉等级。",
        "强依赖线上队友的推线与控制；队友被压线时强行反野极易被反蹲团灭。",
        "围绕先锋、巢虫、小龙打小规模人数差，用前期战果滚雪球。",
        "找开团角度或切关键 C 位，后期伤害下滑时转功能性/反手。",
    ),
    ("JUNGLE", "farm"): (
        "路线高度依赖刷野效率与装备节点，刷完营地立刻接动作，尽量少做低概率空转。",
        "前期反野/被反野压力大，需要中辅给河道与入口视野。",
        "对面抓人露头时优先换另一侧野区或客观资源，不轻易接没装备优势的正面。",
        "靠经济差接管团战输出、拉扯或边路控图，惩戒与阵地并重。",
    ),
    ("JUNGLE", "tank"): (
        "前期刷野偏稳，更看重等级与关键控制技能 CD；经济要求低于核心输出位。",
        "前期单挑弱，入侵必须有人数或线权支撑。",
        "围绕团战型阵容打反手/强开，优先保住己方核心发育。",
        "团战发动机、控场与前排吸收伤害，视野与开团时机决定上限。",
    ),
    ("MIDDLE", "mage"): (
        "用技能线权换“半拍空档”回城、插眼或帮打野，核心是装备节点与蓝量管理。",
        "无位移怕双侧包夹，没视野时贴打野侧站位，留保命技防越塔。",
        "优先保线与河道辐射，TP/支援多看中立资源团，不盲目跟刺客钻没眼野区。",
        "阵地输出、拉扯与反手控场，是团战伤害与拆塔轴心。",
    ),
    ("MIDDLE", "assassin"): (
        "靠单杀威慑或快速清线抢先手，一旦前期没拿到人头/镀层，中期会明显疲软。",
        "进场容错低，游走前必须清线并确认敌方打野/辅助位置。",
        "用线权换上下路击杀与野区入侵，把前期优势转化为推塔与控龙。",
        "侧翼切入、秒杀落单 C 位或逼走位，正面硬接团通常不是强项。",
    ),
    ("MIDDLE", "utility_roam"): (
        "不一定靠单杀赢线，靠推线和游走联动吃团队经济与助攻。",
        "支援路线容易被蹲，提前留眼控入口。",
        "放大野和边路胜率，用大招/支援制造多打少，但要控制断线次数。",
        "二次开团、防切入、补控制与边线快速支援。",
    ),
    ("BOTTOM", "lane_bully"): (
        "前期必须抢 2/抢 3、推线压塔吃镀层；如果对线打不出优势，中后期容错会下降。",
        "压线深极易被打野/中单包夹，需要辅助提前布河道与三角草眼。",
        "用线权换第一条小龙与下路一塔，尽早解放双人路去转线。",
        "靠前期装备领先打滚雪球，注意进场距离别被秒。",
    ),
    ("BOTTOM", "hypercarry"): (
        "前期优先稳补刀、控线防越塔，围绕 2–3 件套节点发力。",
        "对线期最怕被强开硬灌，回推线时宁可放几个兵也别送命。",
        "小龙团看装备是否成型，成型前以止损和吃线为主。",
        "团战核心输出，永远优先打能安全处理到的最近目标，靠拉扯收割。",
    ),
    ("BOTTOM", "utility_poke"): (
        "靠技能消耗与长手拉扯换血，不一定要硬拼推线，但需要持续补经济与功能装。",
        "没硬位移的（如烬、寒冰）极怕绕后，站位要靠团队视野兜底。",
        "可用远程技能先手留人、探草或配合打野控龙，容错相对较高。",
        "拉扯消耗、先手开团/留人、补残局收割，团战更看重角度。",
    ),
    ("UTILITY", "engage"): (
        "靠抢 2、卡草丛和技能威慑帮 AD 拿线权；经济极低，全靠技能命中率。",
        "一旦先手失误或没眼脸探，很容易直接炸穿下路；游走前必须确保 AD 能安全吃线。",
        "推线撞塔或回城顺路时游走中/野，换巢虫、先锋或抓中，收益直观。",
        "找开团角度、卡视野绕后或反手留人保护后排。",
    ),
    ("UTILITY", "enchanter"): (
        "通过换血、护盾与加速帮 AD 稳住对线，中后期靠技能 CD 和装备放大核心。",
        "身板脆、单走极易被抓，做眼必须跟着打野或 AD 一起走。",
        "游走频率通常低于硬辅，更看重陪 AD 推线、控龙区与防越塔。",
        "盯对面切入技能，给护盾/解控/抬血，让 AD 敢站出来打输出。",
    ),
    ("UTILITY", "mage_sup"): (
        "前期推线与压血线能力强，但一旦没拿到优势或被抓几次，功能性会明显弱于软辅/硬辅。",
        "没位移且缺保命，河道无眼时就是提款机。",
        "用线权换龙区控制与拆塔速度，中期靠技能封走位和打 poke。",
        "补消耗、打反手控制与分割战场，团战别站得比前排还靠前。",
    ),
}

POS_STAGE_BODIES = {
    "TOP": (
        "线长单挑多，按英雄类型定兵线（单带重卡线/镀层，坦克重稳吃与防越塔）。",
        "分水岭最明显：单带型开始压二塔逼人回防；坦克/半图型提前推线过河道，用 TP 或绕后接资源团。",
        "单带型看兵线与 TP 绕后二选一；坦克型变成前排开团/吃伤害/保后排，尽量别脱节送赏金。",
    ),
    "JUNGLE": (
        "路线与节奏博弈：抓人型找线权打小规模冲突，刷子型保营地与装备节点，坦克型稳等级与反手。",
        "围绕先锋/巢虫/小龙做视野与换资源；对面露头抓一侧，立刻算另一侧野区或推塔能不能换。",
        "惩戒与阵地博弈：前期抓人/节奏型没滚起雪球就转开团/保核；刷子型靠经济差接管输出。",
    ),
    "MIDDLE": (
        "用清线拿“半拍空档”做眼、帮打野、游走上下；刺客找等级/爆发窗口，法师控蓝与线权。",
        "清完中线后辐射边线与野区，成为团战输出/拉扯轴心或侧翼切入点。",
        "阵地战与反秒杀核心：法师卡安全距离拆塔/打团，刺客盯落单 C 位与绕后路线，别脸探没眼的草。",
    ),
    "BOTTOM": (
        "抢 2/抢 3、控兵线防越塔、围绕第一件大件散件打节点；压制型打线权，大核型控损发育。",
        "吃完下路一塔后常转中或跟辅助控龙区，避免独自去长线吃兵被抓。",
        "最高输出与拆塔杠杆：生存优先于华丽切入，永远先处理能安全打到的目标，等前排与视野铺好再压。",
    ),
    "UTILITY": (
        "用线权、草丛威慑与抢 2 帮 AD 稳住对线；硬辅看先手窗口，软辅看换血与解控，法辅看消耗压制。",
        "游走频率提升，围绕未来 60–90 秒要打的资源提前布眼、排灯、控入口。",
        "视野与保命/开团双线承压：硬辅防绕后或找开团，软辅盯关键技能保核，别一个人去危险区单插眼。",
    ),
}

POS_TITLES = {"TOP": "上单", "JUNGLE": "打野", "MIDDLE": "中单", "BOTTOM": "下路射手", "UTILITY": "辅助"}


def build_extra_notes() -> list[dict]:
    extras = []
    for pos, key, label, short_pos, examples in ARCHETYPE_SPECS:
        a, b, c, d = ARCHETYPE_BODIES[(pos, key)]
        text = f"线权/经济：{a} 风险/视野：{b} 支援/换算：{c} 中后期：{d}"
        extras.append({
            "id": f"ref/macro/arch-{short_pos}-{key}",
            "patch": "general", "positions": [pos],
            "title": f"{POS_TITLES[pos]}·{label}打法画像（示例：{'、'.join(examples)}）",
            "source": SOURCE, "text": text, "modes": ["ranked", "normal"],
        })
    for pos, short_pos in (("TOP", "top"), ("JUNGLE", "jg"), ("MIDDLE", "mid"), ("BOTTOM", "adc"), ("UTILITY", "sup")):
        e, m, l = POS_STAGE_BODIES[pos]
        extras.append({
            "id": f"ref/macro/pos-stage-{short_pos}",
            "patch": "general", "positions": [pos],
            "title": f"{POS_TITLES[pos]}在前中后期的时间轴重心变化",
            "source": SOURCE, "text": f"前期：{e} 中期：{m} 后期：{l}", "modes": ["ranked", "normal"],
        })
    stage_meta = [
        ("early", "前期（对线期，约 0–14 分钟，一塔与镀层未破前）",
         "等级差、补刀/镀层、河道与野区线权、第一轮中立资源",
         "抢 2/抢 3、算打野路线、决定推线还是控线、尽量不送首波赏金"),
        ("mid", "中期（转线期，约 14–25 分钟，外塔陆续告破）",
         "边线兵线位置、TP/游走响应速度、关键成装节点、围绕龙/先锋/高价值野区团的视野",
         "不死守一条线，先推边线 → 抢视野 → 接团/换塔，决定分带牵制还是抱团推压"),
        ("late", "后期（决胜期，25 分钟以后，复活时间长）",
         "大龙/远古龙控制权、兵线推进深度、核心 C 位存活率、赏金与容错",
         "别在没视野或少人时单吃抓单；单带必须有 TP/视野/队友换资源兜底，团战优先打能处理的最近目标与关键控制链"),
    ]
    for key, label, currency, action in stage_meta:
        extras.append({
            "id": f"ref/macro/stage-{key}",
            "patch": "general",
            "title": f"整局时间轴方法：{label}的核心账与关键动作",
            "source": SOURCE, "text": f"阶段定位：{label}。核心货币：{currency}。关键动作：{action}。",
            "modes": ["ranked", "normal"],
        })
    extras.append({
        "id": "ref/macro/stage-mismatch",
        "patch": "general",
        "title": "整局错位信号：前期顺中期卡、优势被翻与前期逆风变阵",
        "source": SOURCE,
        "text": (
            "前期顺但中期卡住：往往是推完线没转成视野/推塔，或者单带型一直在盲目抱团打 5v5。"
            "中期优势但后期被翻：常见于没兵线就硬开大龙、C 位脱节吃控、或者 TP 没算清兵线导致基地/高地被偷。"
            "前期逆风：别强行按优势英雄剧本打后期，改用控线吃经验、换资源止损、等关键装备与防守反击。"
        ),
        "modes": ["ranked", "normal"],
    })
    return extras


def build_hero_notes() -> list[dict]:
    """为 196 个（英雄×位置）显式归属各写一条专属画像笔记：专属特点 + 对应画像四维打法。"""
    cfg = json.loads((ROOT / "src" / "lol_agent" / "rag" / "playstyle_archetypes.json").read_text("utf-8"))
    meta_by_pair = {(a["position"], a["key"]): a for a in cfg["archetypes"]}
    hero_names = json.loads((ROOT / "src" / "lol_agent" / "rag" / "champion_names.json").read_text("utf-8"))[
        "champions"
    ]
    out = []
    for pos, mapping in cfg["assignments"].items():
        for cid_str, entry in mapping.items():
            key = entry["key"]
            am = meta_by_pair[(pos, key)]
            a, b, c, d = ARCHETYPE_BODIES[(pos, key)]
            label = hero_names[cid_str]
            full_name = f"{label['name']} {label['hero_name']}"
            tier_desc = (
                "你的方法论示例直接点名"
                if entry["tier"] == "A" else
                "公开攻略分类资料查证归类（非示例直接点名）"
            )
            text = (
                f"{full_name}在{POS_TITLES[pos]}位置归为「{am['label']}」（归类级别 {entry['tier']} 级：{tier_desc}）。"
                f"英雄特点：{entry['trait']}。"
                f"线权/经济：{a} 风险/视野：{b} 支援/换算：{c} 中后期：{d}"
            )
            out.append({
                "id": entry["note_id"],
                "patch": "general", "positions": [pos],
                "title": f"{full_name}·{POS_TITLES[pos]}打法画像（{am['label']}）",
                "source": SOURCE, "text": text, "modes": ["ranked", "normal"],
            })
    return out


def main() -> int:
    hero_notes = build_hero_notes()
    all_notes = [*TOP_BASE_NOTES, *build_extra_notes(), *hero_notes]
    by_id = {}
    for note in all_notes:
        assert "\n\n" not in note["text"] and len(note["text"]) <= 600, f"笔记需为单段且 ≤600 字：{note['id']}"
        model_note = Note.model_validate(note).model_dump(exclude_none=True)
        if note["id"] in by_id:
            raise ValueError(f"重复 ID：{note['id']}")
        by_id[note["id"]] = model_note

    raw = json.loads(KNOWLEDGE_PATH.read_text("utf-8"))
    drop_ids = set(by_id)
    # 清理历史迁移可能留下的旧 role/top/macro-* 前缀条目
    legacy_ids = {str(i).replace("ref/macro/top-", "role/top/macro-") for i in drop_ids}
    filtered = [
        item for item in raw
        if item.get("id") not in drop_ids and item.get("id") not in legacy_ids
        and not str(item.get("id", "")).startswith("ref/macro/hero-")
    ]
    merged = filtered + list(by_id.values())
    KNOWLEDGE_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"ref/macro 子库共写入 {len(by_id)} 篇方法论笔记，knowledge.json 总条目 {len(merged)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
