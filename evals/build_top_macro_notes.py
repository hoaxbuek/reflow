"""把用户整理的上单六段宏观方法论整理为 ref/macro/top- 方法笔记（独立 macro 子库，不挤常规池）。

写入 knowledge.json（幂等，可重复执行）。
"""
from __future__ import annotations

import json
from pathlib import Path

from lol_agent.rag.retrieval import Note

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_PATH = ROOT / "src" / "lol_agent" / "rag" / "knowledge.json"
SOURCE = "上单宏观方法论整理（用户提供，通用经验非本局实录）"

NOTES = [
    {
        "id": "ref/macro/top-wave-tempo",
        "patch": "general",
        "positions": ["TOP"],
        "title": "兵线时间窗：慢推攒线、快推撞塔与控线回推",
        "source": SOURCE,
        "text": (
            "上单兵线决定回城、游走与被抓的时间窗，原则是先用目的选兵线处理再动手。慢推只补尾刀或让己方略多兵，"
            "攒大线用于防抓拉扯、逼越塔或换镀层窗口，但别在敌塔前莫名阵亡送出大线。快推撞塔用于安全回城补装、重置兵线与腾出手去河道；"
            "回城前没把线撞进塔最容易丢整波兵与镀层。控线多在己方塔前留多出的敌方远程兵，适合压制发育型或缺位移对手与劣势防越塔，"
            "但对游走强的对手盲目控线会放其去边路游走。回推是兵线撞塔后自然回弹，劣势方靠吃塔刀等反弹止血。"
        ),
        "modes": ["ranked", "normal"],
    },
    {
        "id": "ref/macro/top-trade-levels",
        "patch": "general",
        "positions": ["TOP"],
        "title": "对线换血：抢等级窗口、防越塔与装备止损",
        "source": SOURCE,
        "text": (
            "上单对线吃抢二、抢三、抢六的等级经验差；兵线回推时对手常握有兵线或等级优势，不宜硬换血。"
            "动手前先分清英雄模型：谁打一套就拉开赚、谁需要黏住叠层或拉扯才赚，卡对手补刀抬手时偷点一下最难受。"
            "被压线或残血时留好关键控制、位移或保命技能，不被假动作吓出技能；遭遇多人越塔且守不住时果断放塔退草后撤，保经验比送双杀强。"
            "劣势或对线高压时补护甲鞋、魔抗鞋或防御散件属于正常止损，活着才有后续线权，出装要看对线压力而非固定模板。"
        ),
        "modes": ["ranked", "normal"],
    },
    {
        "id": "ref/macro/top-jungle-side",
        "patch": "general",
        "positions": ["TOP"],
        "title": "打野动向与强弱势边：控损与线权交换",
        "source": SOURCE,
        "text": (
            "判断打野动向先结合开局双方下路露面和刷野方向，上半区没视野且兵线压深时默认处于被抓危险窗。"
            "强弱势边看打野刷到哪、团队资源往哪倾斜：自己是强势边才适合前压打穿或先动上半区资源；自己是弱势边的核心目标是少死、控损、"
            "给队友换资源信号，例如敌方上野同时压上时及时报信让队友换小龙或推下路。反哺打野或支援入侵可以牺牲一波兵，"
            "但前提是自家兵线权允许或能换到实质收益；盲目丢两波线去赢不了的架通常直接炸线。"
        ),
        "modes": ["ranked", "normal"],
    },
    {
        "id": "ref/macro/top-tp-three-asks",
        "patch": "general",
        "positions": ["TOP"],
        "title": "传送三问决策账：预期收益对比兵线镀层亏损",
        "source": SOURCE,
        "text": (
            "传送支援的判断公式是预期收益大于兵线与镀层亏损，交之前问三件事：第一兵线处理好了吗，能先推线撞塔再交最稳；"
            "第二落地能不能改变胜负，要有先手反手、能留人或保住核心输出，而不是落地吃控白给；第三不去上路能不能换东西，"
            "例如对手交传送去下路时自己能否拆镀层、拿上一塔或控上半区先锋。不带传送的英雄中期靠推完边线后的半拍空档做视野、"
            "配合中野抓单，比跨半图救火稳定。评估一次传送要看账本两端：拿了什么地图资源，又亏了多少边线经济与塔。"
        ),
        "modes": ["ranked", "normal"],
    },
    {
        "id": "ref/macro/top-split-or-group",
        "patch": "general",
        "positions": ["TOP"],
        "title": "中后期分带牵制与团战选择的判断条件",
        "source": SOURCE,
        "text": (
            "中后期上单先按英雄属性选分带还是跟团：带线强、单挑厉害或有逃生拉扯能力的适合单带，关键是带到敌方必须派人来管，"
            "同时盯小地图缺人信息——只来一人且打得过就继续推，两人以上包夹就拉扯撤退并提醒队友换龙、男爵或中塔。"
            "坦克或强开型上单更看重团战进场时机、卡视野绕后或保护核心输出，不要在没有视野和兵线呼应时脱节单带送赏金。"
            "多线分推时要先把边线推过河道再向资源点靠拢，用兵线逼出敌方走位，再利用人数差或传送形成包夹。"
        ),
        "modes": ["ranked", "normal"],
    },
    {
        "id": "ref/macro/top-review-anchors",
        "patch": "general",
        "positions": ["TOP"],
        "title": "上单复盘三个实用抓手：阵亡前兵线、传送账本与英雄池",
        "source": SOURCE,
        "text": (
            "上单复盘优先抓三个可重复核对的锚点。第一看每次阵亡前一小段时间的兵线与视野：是不是该回城没回、视野空缺还把线压过河道。"
            "第二给每一次传送或游走算一笔账：换回的是人头、小龙、先锋还是推塔，另一边亏掉的是几波兵与多少镀层，收益和亏损要放在同一时间窗对比。"
            "第三控制练习英雄池，把少数英雄的兵线与换血模型打熟，比每局换英雄临场重新算账更容易稳定发挥。评价决策时要区分执行失误与事前信息不足。"
        ),
        "modes": ["ranked", "normal"],
    },
]


def main() -> int:
    raw = json.loads(KNOWLEDGE_PATH.read_text("utf-8"))
    by_id = {note["id"]: note for note in NOTES}
    legacy_ids = {n["id"] for n in NOTES if str(n["id"]).startswith("ref/macro/")}
    legacy_role_ids = {str(i).replace("ref/macro/top-", "role/top/macro-") for i in legacy_ids}
    drop_ids = set(by_id) | legacy_role_ids
    filtered = [item for item in raw if item.get("id") not in drop_ids]
    # 强校验每条都是单段且能被 Note 模型接受
    validated = []
    for note in NOTES:
        assert "\n\n" not in note["text"] and len(note["text"]) <= 600, note["id"]
        validated.append(Note.model_validate(note).model_dump(exclude_none=True))
    merged = filtered + validated
    KNOWLEDGE_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {len(validated)} 篇上单宏观笔记到 {KNOWLEDGE_PATH}（总条目 {len(merged)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
