"""知识库树清单：多级路由 Agent 的可见范围。

树的三级结构：
1. 模式分区（确定性）：由对局事实锁定，模型不可选，清单里只会出现当前模式的分支。
2. 位置分区（确定性）：由对局字段或问题措辞解析，同样以过滤形式生效。
3. 子库分支（模型路由）：baselines / signatures / roles / methods / review，
   路由 Agent 在「当前模式 + 位置」过滤后的剩余分支中选择，并可为每个分支给出查询。

清单只包含非空分支：模型看到的树就是它唯一能到达的范围。
"""
from collections.abc import Collection as _Collection

from lol_agent.rag.retrieval import Note, matches_champions, matches_position, patch_line

COLLECTION_DESCRIPTIONS = {
    "baselines": "健康基准参照：补刀、经济、等级、视野、伤害占比等约值区间，用于判断本局数据好坏。",
    "signatures": "失败签名：把本局数据模式（断崖、拐点、聚集、停滞）对上常见原因与核对动作。",
    "roles": "位置职责清单：该位置该看哪些指标、哪些行为属于职责范围。",
    "methods": "本模式复盘方法：对局方法、证据边界与模式专属注意事项。",
    "review": "口径说明：指标定义、引用与证据边界。",
    "mechanics": "技能机制：本局英雄的被动与技能数值、冷却、消耗与交互细节。",
    "macro": "宏观打法框架：兵线时间窗、换血与强弱边、传送账本、分带团战选择与复盘抓手。",
}


def _in_collection(note: Note, key: str) -> bool:
    if key == "baselines":
        return note.id.startswith(("ref/baseline/", "ref/usage/"))
    if key == "signatures":
        return note.id.startswith("ref/signature/")
    if key == "roles":
        return note.id.startswith("role/")
    if key == "methods":
        return note.id.startswith("mode/")
    if key == "review":
        return note.id.startswith("review/")
    if key == "mechanics":
        return note.id.startswith("mechanics/")
    if key == "macro":
        return note.id.startswith("ref/macro/")
    return False


def build_kb_tree(notes: list[Note], mode_key: str | None, position: str | None,
                  champion_ids: _Collection[int] | None = None, *, patch: str = "general") -> list[dict]:
    """返回当前（模式, 位置, 版本）子树内非空的子库分支清单。

    mode_key 为命名库时只统计显式声明该库成员的笔记；general 池不含 mode/ 笔记，
    因此 methods 分支在通用池中自然为空并被剔除。
    patch 口径与 search() 的常规检索一致：通用笔记始终可见，版本化笔记只在版本匹配时可见，
    避免清单里出现选了却检索不到内容的分支。
    """
    pool = [
        note for note in notes
        if note.modes is not None and mode_key in (note.modes or [])
    ] if mode_key else [note for note in notes if not note.id.startswith("mode/")]
    pool = [note for note in pool if note.patch in {"general", patch_line(patch) or patch}]
    pool = [note for note in pool if matches_position(note, position)]
    pool = [note for note in pool if matches_champions(note, champion_ids)]
    branches = []
    for key, description in COLLECTION_DESCRIPTIONS.items():
        members = [note for note in pool if _in_collection(note, key)]
        if not members:
            continue
        titles = "、".join(note.title for note in members[:3])
        branches.append({
            "key": key,
            "description": description,
            "count": len(members),
            "sample_titles": titles,
        })
    return branches
