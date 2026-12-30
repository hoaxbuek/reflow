import json
from pathlib import Path

import pytest

from lol_agent.core.config import ContextConfig
from lol_agent.domain.review import Match
from lol_agent.features.review.analysis import _source_groups
from lol_agent.features.review.context_packet import ContextPacket
from lol_agent.rag import lol101
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.tools.registry import review_tools


def _empty_opgg_store(tmp_path):
    import sqlite3
    from contextlib import closing
    from lol_agent.rag.stats_store import ensure_schema

    db_path = tmp_path / "empty_stats.sqlite3"
    ensure_schema(db_path)
    with closing(sqlite3.connect(str(db_path))) as db:
        db.execute("INSERT INTO opgg_meta(patch_line, meta_json) VALUES(?,?)",
                   ("26.24", json.dumps({"patch": "26.24", "region": "global", "tier_filter": "emerald_plus"})))
        db.commit()
    from lol_agent.rag.stats_store import OpggStore
    return OpggStore(db_path)


def _mini_card(opp_id=114, side="bad"):
    return {
        "side": side, "rank": 1, "opponent_id": opp_id, "total_games": 12000, "win_games": 5000,
        "win_rate": 41.67, "summary": "对线先稳住补刀，别被先手无谓消耗。",
        "items": ["兰顿之兆的护甲压低普攻伤害，本对位四成人选它。"],
        "runes": ["不灭之握靠换血回血稳住线权。"], "spells": "传送用来回线不丢经验。",
        "laning": [{"stage": "1", "text": "一级站在小兵后面补尾刀。"},
                   {"stage": "3-4", "text": "三级后等对方技能交空再换血。"}],
        "skill_tips": {"Q": "留 Q 打断对方突进。", "W": "W 用来清兵别随便交。"},
        "teamfight": "团战站侧翼保护后排，控制交给对方进场英雄。",
    }


def _mini_snap():
    return {
        "version_id": "16.23", "tier_label": "全段位综合",
        "dictionaries": {
            "items": {"3031": "无尽之刃", "3047": "铁板靴", "1001": "鞋子"},
            "perks": {"8437": "不灭之握", "8446": "爆破"},
            "spells": {"12": "传送", "4": "闪现"},
            "camps": {"REDLIZARD": "红buff(绯红印记树怪)", "KRUG": "石甲虫"},
            "heroes": {"31": "虚空恐惧 科加斯", "114": "无双剑姬 菲奥娜", "2": "狂战士 奥拉夫",
                       "64": "盲僧 李青", "122": "诺克萨斯之手 德莱厄斯", "86": "德玛西亚之力 盖伦"},
        },
        "rankings": {"TOP": [
            {"rank": 1, "hero_id": 266, "tier": "T1", "win_rate": 50.76, "pick_rate": 12.12, "ban_rate": 23.37},
            {"rank": 2, "hero_id": 114, "tier": "T1", "win_rate": 51.45, "pick_rate": 4.11, "ban_rate": 4.3},
        ]},
        "heroes": {
            "31": {
                "lane_stats": {"TOP": {"pick_rate": 4.03, "win_rate": 50.68, "lane_ratio": 39.21}},
                "lanes": {"TOP": {"matchups": [_mini_card(114)]}},
            },
            "64": {
                "lane_stats": {"JUNGLE": {"pick_rate": 6.0, "win_rate": 51.0, "lane_ratio": 95.0}},
                "lanes": {"JUNGLE": {
                    "matchups": [_mini_card(233)],
                    "jungle": [{"side": "blue", "rank": 1, "camps": ["REDLIZARD", "KRUG"],
                                "games": 50000, "pick_rate": 40.0, "win_rate": 52.1}],
                    "build": {
                        "starting": [{"equip_ids": [1001], "pick_rate": 40.0, "win_rate": 51.0}],
                        "shoes": [{"equip_ids": [3047], "pick_rate": 60.0, "win_rate": 50.5}],
                        "core": [{"equip_ids": [3031], "pick_rate": 20.0, "win_rate": 55.0}],
                        "forth": [],
                    },
                    "runes": [{"rank": 1, "keyperk_id": 8437, "primary_ids": [8437, 8446],
                               "sub_ids": [], "stat_ids": [], "pick_rate": 30.0, "win_rate": 52.0, "games": 8000}],
                    "skills": [{"spell_ids": [12, 4], "win_rate": 51.0, "pick_rate": 50.0}],
                    "skill_points": [], "duration": [],
                }},
            },
        },
    }


@pytest.fixture(scope="module")
def notes():
    return load_review_notes(Path("nonexistent"))


def _match(cid=31, oid=2, pos="TOP", patch="16.23.840.6595"):
    return Match(match_id="116932148", server="BGP2", patch=patch, queue_id=420,
                 player_id=1, comparison_id=6, player_champion_id=cid, opponent_champion_id=oid,
                 player_position=pos, opponent_position=pos,
                 frames=[{"minute": 15, "player_gold": 5375, "opponent_gold": 6699}])


def test_resolve_snapshot_exact_alias_and_fallback(tmp_path):
    (tmp_path / "16.23.json").write_text(json.dumps({"version_id": "16.23", "heroes": {"1": {}}}), encoding="utf-8")
    (tmp_path / "16.24.json").write_text(json.dumps({"version_id": "16.24", "heroes": {"1": {}}}), encoding="utf-8")
    _, ver, warn = lol101.resolve_snapshot("16.23.840.6595", str(tmp_path))
    assert ver == "16.23" and warn == ""
    _, ver2, warn2 = lol101.resolve_snapshot("26.23.1", str(tmp_path))
    assert ver2 == "16.23" and warn2 == ""
    _, ver3, warn3 = lol101.resolve_snapshot("16.99.1", str(tmp_path))
    assert ver3 == "16.24" and "非本局精确补丁" in warn3
    _, ver4, warn4 = lol101.resolve_snapshot(None, str(tmp_path))
    assert ver4 == "16.24" and warn4 == ""


def test_format_matchup_card_respects_budget_and_no_partial_lines():
    snap = _mini_snap()
    c = _mini_card(114)
    e = lol101.format_matchup_card(c, player_id=31, lane="TOP", snap=snap, max_chars=300, hypothetical=True)
    assert e["text"].startswith("【假设对位参考·101国服攻略·非本局对位】")
    assert "41.67%" in e["text"] and len(e["text"]) <= 300
    assert e["text"].endswith("非本局实录。")
    # 分段是整段装入，不出现从词中间切断的半截句（分段行数与 body 行都是完整 label:... 格式）。
    assert "分阶段对线：" not in e["text"] or "一级站在小兵后面补尾刀" in e["text"]


def test_hypothetical_prefers_opgg_rate_when_available(monkeypatch, notes):
    # OP.GG 有 科加斯对剑姬 胜率矩阵时：只用 OP.GG，不把 101 胜率塞进模型对比。
    snap = _mini_snap()  # 即便 101 也有 31 vs 114 卡，也不插入
    monkeypatch.setattr(lol101, "resolve_snapshot", lambda patch=None, data_dir="": (snap, "16.23", ""))
    res = review_tools(_match(), notes, None).invoke("search_notes", {"query": "如果对位剑姬怎么打？"})
    mh = res["matchup_hits"]
    assert not [h for h in mh if h["id"].startswith("lol101/")]
    assert any(h["id"].startswith("patch-hypo/") and not h["id"].startswith("patch-hypo-build") for h in mh)
    assert "无 101 专属攻略卡" not in " ".join(h["text"] for h in mh)


def test_hypothetical_falls_back_to_101_when_opgg_missing(monkeypatch, notes, tmp_path):
    # 模拟 OP.GG 矩阵无该对位胜率：用 101 补充卡并进入 quick 前 2 槽。
    import lol_agent.tools.registry as reg
    monkeypatch.setattr(reg, "OPGG_STORE", _empty_opgg_store(tmp_path))
    snap = _mini_snap()
    monkeypatch.setattr(lol101, "resolve_snapshot", lambda patch=None, data_dir="": (snap, "16.23", ""))
    res = review_tools(_match(), notes, None).invoke("search_notes", {"query": "如果对位剑姬怎么打？"})
    mh = res["matchup_hits"]
    assert mh[0]["id"].startswith("lol101/16.23/TOP/31-114")
    assert res["retrieval"].get("lol101_fallback_cards") == 1

    state = {"request": {"question": "如果对位剑姬怎么打？"}, "evidence": [res]}
    m_src, rag = _source_groups(state)
    pkt = ContextPacket.build(ContextConfig(), "sys", state, m_src, rag, profile="quick")
    assert mh[0]["id"] in pkt.report["sections"]["rag"]["kept"]
    comp_or_drop = ({c["ref"] for c in pkt.report["sections"]["rag"]["compressed"]}
                    | {d["ref"] for d in pkt.report["sections"]["rag"]["dropped"]})
    assert mh[0]["id"] not in comp_or_drop


def test_actual_match_opgg_first_then_101_fallback(monkeypatch, notes, tmp_path):
    import lol_agent.tools.registry as reg
    snap = _mini_snap()
    snap["heroes"]["31"]["lanes"]["TOP"]["matchups"].append(_mini_card(2))
    monkeypatch.setattr(lol101, "resolve_snapshot", lambda patch=None, data_dir="": (snap, "16.23", ""))

    # OP.GG 有 科加斯对奥拉夫 胜率：不混 101 卡。
    r1 = review_tools(_match(), notes, None).invoke("search_notes", {"query": "这个对位该怎么打"})
    assert not [h for h in r1.get("matchup_hits", []) if h["id"].startswith("lol101/")]
    assert any(h["id"].startswith("patch-data/") for h in r1.get("matchup_hits", []))

    # OP.GG 无该胜率时：101 卡补充到最前并进入 quick。
    monkeypatch.setattr(reg, "OPGG_STORE", _empty_opgg_store(tmp_path))
    r2 = review_tools(_match(), notes, None).invoke("search_notes", {"query": "这个对位该怎么打"})
    assert r2["matchup_hits"][0]["id"].startswith("lol101/")
    assert r2.get("matchup_focus") is True


def test_recommendation_fallback_to_101_only_when_opgg_empty(monkeypatch, tmp_path):
    import lol_agent.tools.registry as reg
    # 选一个 OP.GG 无推荐数据的场景：构造矩阵 matchups 为空，101 有 61 号英雄 TOP 卡 -> 走 101 补充榜。
    snap = {
        "version_id": "16.24", "tier_label": "全段位综合",
        "dictionaries": {"heroes": {"61": "发条魔灵 奥莉安娜", "31": "虚空恐惧 科加斯", "2": "狂战士 奥拉夫",
                                      "9": "远古恐惧 费德提克"}},
        "rankings": {}, "heroes": {
            "61": {"lane_stats": {"TOP": {"lane_ratio": 100.0, "win_rate": 51.0, "pick_rate": 2.0}},
                   "lanes": {"TOP": {"matchups": [
                       {"side": "good", "rank": 1, "opponent_id": 2, "total_games": 3000, "win_games": 1700,
                        "win_rate": 56.67, "summary": "ok", "items": [], "runes": [], "spells": "",
                        "laning": [], "skill_tips": {}, "teamfight": ""},
                       {"side": "bad", "rank": 1, "opponent_id": 31, "total_games": 3000, "win_games": 1300,
                        "win_rate": 43.33, "summary": "ok", "items": [], "runes": [], "spells": "",
                        "laning": [], "skill_tips": {}, "teamfight": ""},
                   ]}}},
        },
    }
    monkeypatch.setattr(lol101, "resolve_snapshot", lambda patch=None, data_dir="": (snap, "16.24", ""))

    # 先验证 OP.GG 有推荐时不混 101：真实 PATCH_DATA 里奥莉安娜 TOP 有推荐 -> 直接保留 OP.GG。
    r_real = review_tools(None, [], None).invoke("search_notes", {"query": "发条有哪些好对位的英雄"})
    if r_real.get("matchup_hits"):
        assert not [h for h in r_real["matchup_hits"] if h["id"].startswith("lol101/")]

    # 再强制 OP.GG 无矩阵数据 -> 用 101 补充榜。
    monkeypatch.setattr(reg, "OPGG_STORE", _empty_opgg_store(tmp_path))
    r_fb = review_tools(None, [], None).invoke("search_notes", {"query": "发条有哪些好对位的英雄"})
    assert r_fb["matchup_hits"] and r_fb["matchup_hits"][0]["id"].startswith("lol101/")
    assert "OP.GG 当前无该分路全量胜率推荐" in r_fb["matchup_hits"][0]["text"]


def test_explicit_101_strength_jungle_and_no_collision_with_old_queries(monkeypatch):
    snap = _mini_snap()
    monkeypatch.setattr(lol101, "resolve_snapshot", lambda patch=None, data_dir="": (snap, "16.23", ""))
    tools = review_tools(None, [], None)

    st = tools.invoke("search_notes", {"query": "101 上单强度榜"})
    assert "101国服分路强度榜" in st["matchup_hits"][0]["text"] and "50.76%" in st["matchup_hits"][0]["text"]
    assert st["matchup_hits"][0]["source"] == lol101.SOURCE_URL

    jg = tools.invoke("search_notes", {"query": "101 盲僧打野刷野路线"})
    t = jg["matchup_hits"][0]["text"]
    assert "刷野路线：" in t and "红buff(绯红印记树怪)→石甲虫" in t and "REDLIZARD" not in t

    old_q = tools.invoke("search_notes", {"query": "打野路线和插眼视野怎么练？"})
    assert "lol101_query" not in old_q.get("retrieval", {})


def test_sqlite_101_store_integrity():
    import sqlite3
    from contextlib import closing
    from lol_agent.rag.stats_store import Lol101Store, stats_db_path

    db_path = stats_db_path()
    if not db_path.exists():
        pytest.skip("stats.sqlite3 未生成（默认路径与 LOL_RAG_DATA_DIR 均无）")
    store = Lol101Store()
    vers = store.available_versions()
    assert "16.23" in vers and "16.24" in vers
    assert store.count_cards("16.23") >= 2000 and store.count_cards("16.24") >= 2000
    # 抽查样本胜率一致性 + 字典覆盖
    with closing(sqlite3.connect(str(db_path))) as db:
        rows = db.execute("SELECT version, card_json FROM lol101_matchups LIMIT 300").fetchall()
    for ver, cj in rows:
        c = json.loads(cj)
        assert abs(c["win_games"] / c["total_games"] * 100 - c["win_rate"]) < 0.06
        meta = store.get_meta(ver)
        detail = store.get_lane_detail(ver, 31, "TOP")
        assert isinstance(meta.get("dictionaries"), dict)
    assert isinstance(detail, dict)
