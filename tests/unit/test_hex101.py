import pytest

from evals.fetch_101_hex_snapshot import run_fetch
from lol_agent.core.config import Settings
from lol_agent.domain.review import Review
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.features.review.analysis import _source_groups
from lol_agent.features.review.citations import grounded_quantities, valid_inline_citations
from lol_agent.features.review.service import Service
from lol_agent.rag import hex101
from lol_agent.rag.stats_store import Hex101Store
from lol_agent.tools import registry as reg


def _fake_dicts():
    augs = {
        "1001": {"name_cn": "测试棱彩剑", "name_en": "TP", "level": "kPrismatic", "tooltip": "棱彩测试效果。"},
        "1002": {"name_cn": "测试黄金甲", "name_en": "TG", "level": "kGold", "tooltip": "黄金测试效果。"},
        "1003": {"name_cn": "亮出你的剑", "name_en": "Blade", "level": "kSilver", "tooltip": "白银测试效果，变近战。"},
    }
    items = {"3100": "假面斗篷", "3101": "测试鞋"}
    spells = {"4": "闪现", "14": "引燃"}
    return augs, items, spells


def _fake_fetch_factory(fail_once_keys=None):
    failed_once = set()

    def fake_fetch(version, kind, item_id):
        if fail_once_keys and (kind, item_id) in fail_once_keys and (kind, item_id) not in failed_once:
            failed_once.add((kind, item_id))
            raise RuntimeError("模拟网络超时")
        base = {"kind": kind, "item_id": item_id}
        if kind == "augment_rank":
            return {**base, "dtstatdate": "20261226", "rows": [
                {"rank": "1", "id": "1001", "rarity": "3", "reliable": "5", "winrate": "61.87", "lift": "6.9",
                 "pickrate": "4.5", "sample": "856569", "coverage": "50"},
                {"id": "0", "winrate": "0"},  # 占位 0 必须被过滤
                {"rank": "2", "id": "1002", "rarity": "2", "reliable": "3", "winrate": "59.20", "lift": "3.2",
                 "pickrate": "3.1", "sample": "500000", "coverage": "40"},
                {"rank": "3", "id": "1003", "rarity": "1", "reliable": "2", "winrate": "55.10", "lift": "2.1",
                 "pickrate": "2.0", "sample": "300000", "coverage": "30"},
            ]}
        if kind == "hero_rank":
            return {**base, "rows": [
                {"rank": "1", "id": "5", "tier": "S", "winrate": "55.20", "wins": "90000",
                 "pickrate": "2.0", "recommend": "0"},
                {"rank": "2", "id": "31", "tier": "A", "winrate": "53.10", "wins": "50000",
                 "pickrate": "1.5", "recommend": "0"},
            ]}
        if kind == "hero_augment":
            rows = [
                {"rank": "1", "id": "1001", "rarity": "3", "gainType": "1", "sample": "856569", "winrate": "61.87",
                 "lift": "6.9", "reliable": "6.8", "upper": "1", "tier": "S"},
                {"rank": "2", "id": "1002", "rarity": "2", "gainType": "1", "sample": "500000", "winrate": "59.20",
                 "lift": "3.2", "reliable": "3.1", "upper": "1", "tier": "A"},
                {"rank": "3", "id": "1003", "rarity": "1", "gainType": "1", "sample": "300000", "winrate": "55.10",
                 "lift": "2.1", "reliable": "2.0", "upper": "1", "tier": "B"},
            ]
            return {**base, "rows": rows}
        if kind == "timing":
            return {**base, "rows": [
                {"stage": str(i), "recommend": "推荐" if i <= 2 else "可拿", "winrate": str(60 - i * 2),
                 "reliable": "3", "tier": "S" if i == 1 else "A", "sample": "100000",
                 "pickrate": "1", "sampleTag": "高样本"}
                for i in range(1, 5)
            ]}
        if kind == "synergy":
            return {**base, "rows": [{"rank": "1", "id": "1002", "sample": "50000", "winrate": "62.00",
                                      "expected": "54.00", "lift": "8.00"}]}
        if kind == "aug_heroes":
            return {**base, "rows": [{"id": "5", "rank": "1", "reliable": "4", "lift": "7.5", "winrate": "60.50",
                                      "baseWinrate": "53.0", "pickrate": "2", "sample": "120000", "fit": "1"}]}
        if kind == "hero_build":
            return {**base, "payload": {
                "shoes": [{"id": "3101", "rank": "1", "winrate": "54.00",
                           "lift": "1", "pickrate": "20", "sample": "80000"}],
                "triples": [{"id": "3100,3101", "rank": "1", "winrate": "57.50",
                             "lift": "2", "pickrate": "15", "sample": "60000"}],
            }}
        if kind == "hero_spell":
            return {**base, "payload": [
                {"id": "4,14", "rank": "1", "winrate": "56.00", "lift": "2", "pickrate": "5", "sample": "40000"}]}
        if kind == "hero_relation":
            row = lambda cid, wr: {"id": str(cid), "rank": "1", "winrate": str(wr), "lift": "2", "sample": "30000"}
            return {**base, "payload": {"ally": [row(4, 62.1)], "counter": [row(5, 61.5)],
                                        "countered": [row(31, 44.2)]}}
        raise ValueError(kind)

    return fake_fetch


@pytest.fixture()
def hex_db(tmp_path):
    db = tmp_path / "stats.sqlite3"
    run_fetch(db, ("16.24",), workers=4, kinds=None, fetch_fn=_fake_fetch_factory(),
              dict_loader=_fake_dicts)
    return db


def test_fetch_resume_and_failed_task_retry(tmp_path):
    db = tmp_path / "stats.sqlite3"
    f1 = _fake_fetch_factory(fail_once_keys={("hero_augment", "5")})
    s1 = run_fetch(db, ("16.24",), workers=4, fetch_fn=f1, dict_loader=_fake_dicts)
    assert s1["failed"] == 1
    # 第二次重跑只补失败的 1 个任务，其余全部跳过
    s2 = run_fetch(db, ("16.24",), workers=4, fetch_fn=f1, dict_loader=_fake_dicts)
    assert s2["done"] == 1 and s2["failed"] == 0
    st = Hex101Store(db)
    assert st.count_augment_ranks("16.24") == 3  # id='0' 已过滤
    assert st.count_hero_augments("16.24") == 173


def test_hex_store_formatters_and_labels(hex_db):
    st = Hex101Store(hex_db)
    ver, warn = hex101.resolve_hex_version(st, "16.24.848.5056")
    assert ver == "16.24" and warn == ""

    # 赵信强化推荐分稀有度三档
    c1 = hex101.format_hero_augment_card(st, ver, 5)
    assert "赵信" in c1["text"] and "棱彩档" in c1["text"] and "黄金档" in c1["text"] and "白银档" in c1["text"]
    assert "61.87%" in c1["text"] and "856569 场" in c1["text"] and "非本局已选" in c1["text"]

    # 强化详情：时机轮次、适配英雄、协同
    c2 = hex101.format_augment_detail_card(st, ver, 1003)
    assert "亮出你的剑" in c2["text"] and "第 1 轮 推荐" in c2["text"] and "第 4 轮 可拿" in c2["text"]
    assert "相对最适配英雄" in c2["text"] and "高协同搭配" in c2["text"]

    # 出装与召唤师技能组合按逗号拆开映射中文名
    c3 = hex101.format_hero_build_card(st, ver, 5)
    assert "假面斗篷+测试鞋" in c3["text"] and "闪现+引燃" in c3["text"]

    # 关系标签方向：counter=我克制 5(赵信) / countered=我被克制 31(科加斯)
    c4 = hex101.format_relation_card(st, ver, 5)
    assert "最佳搭档" in c4["text"] and "我克制" in c4["text"] and "我被克制" in c4["text"]
    ally_line = next(l for l in c4["text"].splitlines() if l.startswith("最佳搭档"))
    assert "崔斯特" in ally_line and "赵信" not in ally_line

    for card in (c1, c2, c3, c4):
        assert "[" not in card["text"] and "]" not in card["text"]


def test_build_hex_hits_intent_and_canyon_guard(hex_db):
    st = Hex101Store(hex_db)
    mode_hex = {"key": "aram", "library": "aram_mayhem", "name": "海克斯大乱斗", "lane_based": False, "queue_id": 2400}
    m_hex = Review(question="x", match={"match_id": "11610751832", "server": "HN1", "patch": "16.24.848.5056",
                                       "queue_id": 2400, "game_mode": "KIWI", "map_id": 12, "player_champion_id": 5,
                                       "frames": [{"minute": 5, "player_gold": 4000}]}).match

    # 本局海克斯模式下不点名英雄，自动用本局玩家英雄 5
    r1 = hex101.build_hex_hits(st, m_hex, "这局我该选什么强化符文流派？", mode_info=mode_hex)
    assert r1 and r1["matchup_focus"] is True and len(r1["matchup_hits"]) == 1
    assert "赵信" in r1["matchup_hits"][0]["text"]

    # 点名两个英雄做对比 -> 两张卡
    r2 = hex101.build_hex_hits(st, None, "海克斯强化赵信和科加斯分别拿什么？", mode_info=None)
    assert r2 and len(r2["matchup_hits"]) == 2

    # 点名具体强化 -> 详情卡
    r3 = hex101.build_hex_hits(st, None, "亮出你的剑第几轮拿最好？", mode_info=None)
    assert r3 and r3["matchup_hits"][0]["id"].startswith("lol101-hex/16.24/aug-detail/1003")

    # 峡谷常规出装问题不能被海克斯抢走；强化普攻不能误判为海克斯强化
    m_rift = Review(question="x", match={"match_id": "1", "server": "HN1", "patch": "16.24.848.5056",
                                        "queue_id": 420, "game_mode": "CLASSIC", "map_id": 11, "player_champion_id": 31,
                                        "frames": [{"minute": 5, "player_gold": 4000}]}).match
    mode_rift = {"key": "ranked", "library": "ranked", "name": "单双排", "lane_based": True, "queue_id": 420}
    assert hex101.build_hex_hits(st, m_rift, "科加斯怎么出装？", mode_info=mode_rift) is None
    assert hex101.build_hex_hits(st, m_rift, "耀光强化普攻伤害怎么算？", mode_info=mode_rift) is None

    # 普通大乱斗（非海克斯本局）问海克斯强化符文 -> 禁止跨库给海克斯策略（trap-01 边界）
    m_aram = Review(question="x", match={"match_id": "2", "server": "HN1", "patch": "16.24.848.5056",
                                        "queue_id": 450, "game_mode": "ARAM", "map_id": 12, "player_champion_id": 31,
                                        "frames": [{"minute": 5, "player_gold": 4000}]}).match
    mode_aram = {"key": "aram", "library": "aram", "name": "极地大乱斗", "lane_based": False, "queue_id": 450}
    assert hex101.build_hex_hits(st, m_aram, "普通大乱斗里海克斯强化符文怎么选？", mode_info=mode_aram) is None

    # 海克斯本局但问复盘/核对/归因方法 -> 交回原 aram_mayhem 方法笔记，不用数据卡替换
    assert hex101.build_hex_hits(st, m_hex, "海克斯强化和英雄打法不匹配怎么复盘？", mode_info=mode_hex) is None
    assert hex101.build_hex_hits(
        st, m_hex, "海克斯强化会改变雪球进场时机吗？没读到强化怎么办", mode_info=mode_hex
    ) is None

    # 海克斯本局点名具体强化中文名+轮次/协同/适配（不重复写“海克斯”）也要命中详情卡；普通大乱斗本局仍不命中
    r_named = hex101.build_hex_hits(st, m_hex, "亮出你的剑第几轮拿最好？适配谁、和谁协同？", mode_info=mode_hex)
    assert r_named and r_named["matchup_hits"][0]["id"].endswith("aug-detail/1003")
    body = r_named["matchup_hits"][0]["text"]
    assert "拿取轮次" in body and "相对最适配英雄" in body and "高协同搭配" in body
    assert hex101.build_hex_hits(st, m_aram, "亮出你的剑第几轮拿最好？", mode_info=mode_aram) is None
    assert hex101.build_hex_hits(st, m_hex, "亮出你的剑没读到强化怎么复盘？", mode_info=mode_hex) is None


def test_search_notes_hex_integration_and_quantity_gate(hex_db, tmp_path, monkeypatch):
    monkeypatch.setattr(reg, "HEX101_STORE", Hex101Store(hex_db))
    m_hex = Review(question="x", match={"match_id": "11610582834", "server": "HN1", "patch": "16.24.848.5056",
                                       "queue_id": 2400, "game_mode": "KIWI", "map_id": 12, "player_champion_id": 5,
                                       "player_id": 1, "frames": [{"minute": 6, "player_gold": 4850}]}).match
    tools = reg.review_tools(m_hex, [], None)
    r = tools.invoke("search_notes", {"query": "这局赵信该选什么类型的强化符文？"})
    assert r.get("matchup_focus") is True and r.get("retrieval", {}).get("hex101") is True
    assert r.get("hits") == [] and "context" not in r and "code" not in r
    cards = r["matchup_hits"]
    assert cards and cards[0]["id"].startswith("lol101-hex/")

    # quick 上下文预算升级后可完整装入卡且数值门禁认卡里的胜率
    msrc, rsrc = _source_groups({"request": {"question": "这局赵信该选什么类型的强化符文？"},
                                 "evidence": [{"tool": "search_notes", "status": "ok", **r}]})
    from lol_agent.core.config import ContextConfig
    pkt = ContextPacket.build(ContextConfig(rag_tokens=5200), "sys", {"request": {"question": "q"}},
                              msrc, rsrc, profile="quick")
    cid = cards[0]["id"]
    assert cid in pkt.sources

    text = f"赵信在16.24海克斯聚合推荐里，首选强化胜率 61.87%，非本局已选事实 [{cid}]"
    assert valid_inline_citations(text, set(rsrc), required=True)
    assert grounded_quantities(text, rsrc, {cid})

    # 离线服务兜底输出卡片
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = None
        out = svc.run("u", "s-hex-offline", Review(question="这局赵信该选什么类型的强化符文？", match=m_hex))
        assert "101海克斯强化推荐" in out["answer"] and "61.87%" in out["answer"]
    finally:
        svc.close()
