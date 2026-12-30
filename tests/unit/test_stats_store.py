import sqlite3
import time
from contextlib import closing

from lol_agent.rag.stats_store import (
    Hex101Store,
    Lol101Store,
    OpggStore,
    ensure_schema,
    import_lol101_snapshot,
    import_opgg_payload,
    stats_db_path,
)
from lol_agent.rag import lol101
from lol_agent.rag.matchup import build_matchup_hits, resolve_patch_data


def _payload(tag="26.24", wr="55.50"):
    return {
        "patch": tag, "patch_line": tag, "region": "global", "tier_filter": "emerald_plus",
        "roles": {"ahri": ["MID"]},
        "matchups": {"ahri|MID|yasuo": {"win_rate": wr, "games": "1000", "label": "优势", "reliability": "高"}},
        "builds": {"ahri|MID": {"tier": "T1", "win_rate": wr, "runes": "电刑",
                                 "build": "残疫", "boots": "法师之靴", "skills": "Q>W"}},
    }


def test_sqlite_store_row_level_queries_and_version_isolation(tmp_path):
    db_path = tmp_path / "stats.sqlite3"
    ensure_schema(db_path)
    with closing(sqlite3.connect(str(db_path))) as db:
        import_opgg_payload(db, _payload("26.24", "55.50"))
        import_opgg_payload(db, _payload("26.23", "44.20"))

    store = OpggStore(db_path)
    assert set(store.available_lines()) == {"26.24", "26.23"}
    # 规范化后角色键是 MIDDLE 而非 MID
    assert store.get_roles("26.24", "ahri") == ["MIDDLE"]
    assert store.get_matchup("26.24", "ahri", "MIDDLE", "yasuo")["win_rate"] == "55.50"
    assert store.get_matchup("26.23", "ahri", "MIDDLE", "yasuo")["win_rate"] == "44.20"
    assert store.get_build("26.24", "ahri", "MIDDLE")["runes"] == "电刑"

    # 覆盖写一个版本，不影响另一个版本
    with closing(sqlite3.connect(str(db_path))) as db:
        import_opgg_payload(db, _payload("26.24", "60.00"))
    assert store.get_matchup("26.24", "ahri", "MIDDLE", "yasuo")["win_rate"] == "60.00"
    assert store.get_matchup("26.23", "ahri", "MIDDLE", "yasuo")["win_rate"] == "44.20"

    # resolve_patch_data 与 LineView 走同一接口（生产用 SQLite，零大字典加载）
    line, view, warn = resolve_patch_data(store, "16.24.1")
    assert line == "26.24" and warn == ""
    assert view.matchup("ahri", "MIDDLE", "yasuo")["win_rate"] == "60.00"
    hits = build_matchup_hits([], store, {
        "kind": "recommendation", "direction": "self_opponents", "player_id": 103,
        "lane": "MIDDLE", "good": True, "limit": 5,
    }, patch="16.24")
    assert len(hits) == 1 and "60.00%" in hits[0]["text"]


def test_lol101_sqlite_store_view_compatible_with_formatters(tmp_path):
    db_path = tmp_path / "stats.sqlite3"
    ensure_schema(db_path)
    snap = {
        "version_id": "16.24", "version_public_date": "2026-12-10", "tier_label": "全段位综合",
        "dictionaries": {"items": {"3031": "无尽之刃"}, "perks": {"8437": "不灭之握"},
                         "spells": {"4": "闪现"}, "camps": {"KRUG": "石甲虫"},
                         "heroes": {"31": "虚空恐惧 科加斯", "114": "无双剑姬 菲奥娜", "64": "盲僧 李青"}},
        "rankings": {"TOP": [{"rank": 1, "hero_id": 114, "tier": "T1",
                              "win_rate": 51.5, "pick_rate": 4.0, "ban_rate": 3.0}]},
        "heroes": {
            "31": {"lane_stats": {"TOP": {"win_rate": 50.1, "lane_ratio": 80.0}},
                   "lanes": {"TOP": {
                       "matchups": [{"side": "bad", "rank": 1, "opponent_id": 114, "total_games": 1000,
                                     "win_games": 450, "win_rate": 45.0, "summary": "稳住发育。",
                                     "items": [], "runes": [], "spells": "", "laning": [], "skill_tips": {},
                                     "teamfight": "保护后排"}],
                       "build": {"starting": [], "shoes": [], "core": [], "forth": []},
                   }}},
            "64": {"lane_stats": {"JUNGLE": {"win_rate": 51.2, "lane_ratio": 99.0}},
                   "lanes": {"JUNGLE": {
                       "matchups": [], "build": {},
                       "jungle": [{"side": "blue", "rank": 1, "camps": ["KRUG"],
                                   "games": 900, "pick_rate": 50.0, "win_rate": 53.0}],
                   }}},
        },
    }
    with closing(sqlite3.connect(str(db_path))) as db:
        lanes_n, cards_n = import_lol101_snapshot(db, snap)
    assert (lanes_n, cards_n) == (2, 1)

    store = Lol101Store(db_path)
    view = store.view("16.24")
    card, _ = lol101.find_matchup_card(view, 31, 114, "TOP")
    assert card is not None
    entry = lol101.format_matchup_card(card, player_id=31, lane="TOP", snap=view)
    assert "45.0%" in entry["text"] and "虚空恐惧 科加斯" in entry["text"]

    # 无卡返回 None；best_lane_by_ratio 与 build_lane_guide 在视图上工作
    assert lol101.find_matchup_card(view, 31, 2, "TOP")[0] is None
    assert lol101.best_lane_by_ratio(view, 64) == "JUNGLE"
    st = lol101.format_strength_entry(view, "TOP")
    assert "51.5%" in st["text"]


def test_default_stats_sqlite_exists_and_queries_fast():
    db_path = stats_db_path()
    if not db_path.exists():
        import pytest
        pytest.skip("stats.sqlite3 未生成（默认路径与 LOL_RAG_DATA_DIR 均无）")
    # 运行库文件存在时，查询单对位与单个分路详情的耗时在毫秒级（<50ms 含开连接）
    store = OpggStore(db_path)
    t0 = time.perf_counter()
    st = store.get_matchup("26.24", "chogath", "TOP", "olaf")
    dt_ms = (time.perf_counter() - t0) * 1000
    assert st is not None and st["win_rate"] == "49.22"
    assert dt_ms < 50

    t1 = time.perf_counter()
    v, ver, _ = lol101.resolve_snapshot("16.23.840.6595")
    card, _ = lol101.find_matchup_card(v, 31, 875, "TOP")
    dt2_ms = (time.perf_counter() - t1) * 1000
    assert ver == "16.23" and card is not None
    assert dt2_ms < 50


def test_readonly_stores_handle_uri_special_chars_in_path(tmp_path):
    db_path = tmp_path / "dir#1%20" / "stats.sqlite3"
    ensure_schema(db_path)
    with closing(sqlite3.connect(str(db_path))) as db:
        import_opgg_payload(db, _payload("26.24", "52.10"))

    assert OpggStore(db_path).get_matchup("26.24", "ahri", "MIDDLE", "yasuo")["win_rate"] == "52.10"
    assert Lol101Store(db_path).available_versions() == []
    assert Hex101Store(db_path).available_versions() == []
