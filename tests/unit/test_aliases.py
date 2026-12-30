import json
from pathlib import Path

import pytest

from evals.build_alias_table import build_table
from lol_agent.domain.review import Match
from lol_agent.rag import aliases
from lol_agent.rag.retrieval import Note, load_review_notes
from lol_agent.tools.registry import review_tools

ROSTER_PATH = Path("src/lol_agent/rag/champion_names.json")
TABLE_PATH = Path("src/lol_agent/rag/game_aliases.json")


def _mini_lcu_data():
    return {
        "champions": [
            {"id": 114, "alias": "Fiora", "name": "无双剑姬", "description": "菲奥娜"},
            {"id": 122, "alias": "Darius", "name": "诺克萨斯之手", "description": "德莱厄斯"},
        ],
        "items": [
            {"id": 3124, "name": "鬼索的狂暴之刃", "inStore": True},
            {"id": 223124, "name": "鬼索的狂暴之刃", "inStore": True},
            {"id": 3004, "name": "魔宗", "inStore": True},
        ],
        "spells": [{"id": 14, "name": "引燃"}, {"id": 714, "name": "引燃"}],
        "perks": [{"id": 8112, "name": "电刑"}],
    }


def _mini_roster():
    return {"champions": {
        "114": {"name": "无双剑姬", "hero_name": "菲奥娜", "en": "Fiora"},
        "122": {"name": "诺克萨斯之手", "hero_name": "德莱厄斯", "en": "Darius"},
    }}


def test_game_alias_table_structure_and_coverage():
    payload = json.loads(TABLE_PATH.read_text("utf-8"))
    entries = payload["entries"]
    assert payload["sources"] and entries
    types = {e["type"] for e in entries}
    assert {"champion", "monster", "item", "spell", "rune", "mode"} <= types
    champs = [e for e in entries if e["type"] == "champion"]
    assert len(champs) == 173
    for e in entries:
        assert e["name"] and isinstance(e["aliases"], list)
        if e["type"] in ("champion", "item", "spell", "rune"):
            assert isinstance(e["id"], int)
        else:
            assert isinstance(e["id"], str)
    items = [e for e in entries if e["type"] == "item"]
    assert all(1000 <= e["id"] < 10000 for e in items)
    spells = [e for e in entries if e["type"] == "spell"]
    assert all(1 <= e["id"] < 100 for e in spells)
    assert not Path("src/lol_agent/rag/champion_aliases.json").exists()


def test_knowledge_alias_lookup_http_endpoint(tmp_path):
    from fastapi.testclient import TestClient
    from lol_agent.app.api import create_app
    from lol_agent.core.config import Settings

    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path),
                                  "LOL_API_TOKENS": '{"reader":"alias-token"}'})
    headers = {"Authorization": "Bearer alias-token"}
    with TestClient(create_app(settings)) as client:
        r = client.get("/knowledge/aliases?q=羊刀&type=item", headers=headers)
        assert r.status_code == 200 and r.json()["entities"][0]["id"] == 3124

        r2 = client.get("/knowledge/aliases?q=石头人", headers=headers)
        assert {e["type"] for e in r2.json()["entities"]} == {"champion", "monster"}

        # 整句里含野怪与装备外号时走句中识别。
        r3 = client.get("/knowledge/aliases?q=刷完河蟹回家买羊刀", headers=headers)
        names = {e["name"] for e in r3.json()["entities"]}
        assert "峡谷迅捷蟹" in names and "鬼索的狂暴之刃" in names

        assert client.get("/knowledge/aliases?q=羊刀").status_code == 401
        assert client.get("/knowledge/aliases?q=羊刀&type=bad", headers=headers).status_code == 422


def test_build_table_audits_and_official_id_resolution():
    import evals.build_alias_table as builder

    lcu_data = {
        **_mini_lcu_data(),
        "champions": [
            {"id": 114, "alias": "Fiora", "name": "无双剑姬", "description": "菲奥娜"},
            {"id": 122, "alias": "Darius", "name": "诺克萨斯之手", "description": "德莱厄斯"},
            {"id": 2, "alias": "Olaf", "name": "狂战士", "description": "奥拉夫"},
        ],
    }
    roster = {"champions": {
        "114": {"name": "无双剑姬", "hero_name": "菲奥娜", "en": "Fiora"},
        "122": {"name": "诺克萨斯之手", "hero_name": "德莱厄斯", "en": "Darius"},
        "2": {"name": "狂战士", "hero_name": "奥拉夫", "en": "Olaf"},
    }}
    orig_items = dict(builder.ITEM_ALIASES_BY_NAME)
    orig_mon = list(builder.MONSTER_ENTRIES)
    orig_runes = dict(builder.RUNE_ALIASES_BY_NAME)
    orig_spells = dict(builder.SPELL_ALIASES_BY_NAME)
    orig_nicks = dict(builder.NICKNAMES_BY_ALIAS)
    try:
        builder.NICKNAMES_BY_ALIAS.clear()
        builder.ITEM_ALIASES_BY_NAME.clear()
        builder.MONSTER_ENTRIES.clear()
        builder.RUNE_ALIASES_BY_NAME.clear()
        builder.SPELL_ALIASES_BY_NAME.clear()
        builder.SPELL_ALIASES_BY_NAME.update({"引燃": (["点燃"], True)})

        # 装备解析取 4 位标准 ID（排除 223124 模式复制件），技能取标准 <100 ID。
        builder.ITEM_ALIASES_BY_NAME.update({"鬼索的狂暴之刃": ["羊刀"]})
        lcu_with_item = {**lcu_data, "items": _mini_lcu_data()["items"],
                         "spells": _mini_lcu_data()["spells"]}
        table = build_table(lcu_with_item, roster)
        items = [e for e in table["entries"] if e["type"] == "item"]
        assert items[0]["id"] == 3124 and items[0]["in_store"] is True
        spells = {e["name"]: e["id"] for e in table["entries"] if e["type"] == "spell"}
        assert spells["引燃"] == 14

        # 跨类别同名（怪物「石头人」与英雄「石头人」）允许，同类别重复则报错。
        builder.NICKNAMES_BY_ALIAS.clear()
        builder.NICKNAMES_BY_ALIAS.update({"Fiora": ["石头人"]})
        builder.MONSTER_ENTRIES.append({"key": "krug_camp", "name": "远古石甲虫", "aliases": ["石头人"]})
        build_table(lcu_with_item, roster)  # 跨类别同名合法
        builder.MONSTER_ENTRIES.clear()
        builder.NICKNAMES_BY_ALIAS.update({"Darius": ["石头人"]})
        with pytest.raises(ValueError, match="重名|重复"):
            build_table(lcu_with_item, roster)

        # 已移除符文不在 LCU perks 列表时必须报错，不能硬挂 ID。
        builder.NICKNAMES_BY_ALIAS.clear()
        builder.RUNE_ALIASES_BY_NAME.update({"相位猛冲": ["相位"]})
        with pytest.raises(ValueError, match="perks.json"):
            build_table(lcu_with_item, roster)
    finally:
        builder.NICKNAMES_BY_ALIAS.clear()
        builder.NICKNAMES_BY_ALIAS.update(orig_nicks)
        builder.ITEM_ALIASES_BY_NAME.clear()
        builder.ITEM_ALIASES_BY_NAME.update(orig_items)
        builder.MONSTER_ENTRIES.clear()
        builder.MONSTER_ENTRIES.extend(orig_mon)
        builder.RUNE_ALIASES_BY_NAME.clear()
        builder.RUNE_ALIASES_BY_NAME.update(orig_runes)
        builder.SPELL_ALIASES_BY_NAME.clear()
        builder.SPELL_ALIASES_BY_NAME.update(orig_spells)


def test_lookup_entities_by_category_handles_cross_type_homonyms():
    # 「石头人」在英雄类别是墨菲特 54，在野怪类别是远古石甲虫营地。
    champ_hits = aliases.lookup_entities("石头人", entity_type="champion")
    mon_hits = aliases.lookup_entities("石头人", entity_type="monster")
    assert [e["id"] for e in champ_hits] == [54]
    assert [e["name"] for e in mon_hits] == ["远古石甲虫"]
    all_hits = aliases.lookup_entities("石头人")
    assert {e["type"] for e in all_hits} == {"champion", "monster"}

    # 蛤蟆查野怪类别是魔沼蛙；点燃查技能是引燃 14；羊刀查装备是鬼索的狂暴之刃 3124。
    assert [e["name"] for e in aliases.lookup_entities("蛤蟆", "monster")] == ["魔沼蛙"]
    assert aliases.lookup_entities("蛤蟆", "champion") == []
    assert aliases.lookup_entities("点燃", "spell")[0]["id"] == 14
    assert aliases.lookup_entities("羊刀", "item")[0]["name"] == "鬼索的狂暴之刃"
    assert aliases.lookup_entities("剑姬", "champion")[0]["id"] == 114
    assert aliases.resolve_alias("剑姬") == 114 and aliases.resolve_alias("没收录xyz") is None


def test_entities_in_text_longest_first_no_subword_cuts():
    ents = aliases.entities_in_text("纳什之牙还是纳什男爵强", ("item", "monster"))
    matched = [(e["name"], e["matched"]) for e in ents]
    assert ("纳什之牙", "纳什之牙") in matched
    # 「纳什之牙」整体先占位，不会把里面的「纳什」错切成男爵。
    assert ("纳什男爵", "纳什") not in matched
    assert any(e["type"] == "monster" and e["name"] == "纳什男爵" for e in ents)


def test_champions_in_text_nicknames_and_guards():
    assert aliases.champions_in_text("大虫子对剑姬") == [31, 114]
    assert aliases.champions_in_text("偷男怎么打诺手") == [517, 122]
    assert aliases.champions_in_text("中单打劫怎么打") == [238]
    assert aliases.champions_in_text("霞怎么打") == [498]
    # 野怪外号（蛤蟆/三狼/F6）绝不混进英雄识别。
    assert aliases.champions_in_text("这把打野先刷蛤蟆和三狼再去F6") == []
    for negative in ("晚霞真好看", "洛阳怎么玩", "灰烬使者出装", "容易打不过怎么复盘",
                     "炽天使之拥怎么合成", "这局破败王者之刃适合谁"):
        assert aliases.champions_in_text(negative) == [], negative


def test_expand_search_query_safe_whitelist():
    q, recs = aliases.expand_search_query("羊刀和破败怎么选")
    assert q.startswith("羊刀和破败怎么选 ") and "鬼索的狂暴之刃" in q and "破败王者之刃" in q
    assert len(recs) == 2

    q_tp, _ = aliases.expand_search_query("带点燃还是TP")
    assert "引燃" in q_tp and "传送" in q_tp

    # 日常词（治疗/护盾/蛤蟆）与非白名单词条不自动改写；已写出官方全名或「破败王」不重复扩展。
    for q0 in ("这局治疗效果怎么提升", "护盾收益高吗", "蛤蟆营地几点刷", "破败王怎么打",
               "这局破败王者之刃适合谁", "羊刀鬼索的狂暴之刃区别"):
        out, added = aliases.expand_search_query(q0)
        assert out == q0 and added == [], q0


def test_search_notes_expands_item_nickname_for_retrieval():
    note = Note(id="review/test-yangdao", patch="general", title="鬼索的狂暴之刃攻速流",
                source="测试", text="鬼索的狂暴之刃提供攻速叠加，适合持续输出英雄。",
                keywords=[], modes=["ranked"], positions=[])
    match = Match(match_id="M1", server="BGP2", patch="26.24", queue_id=420,
                  player_position="BOTTOM", frames=[{"minute": 10, "player_gold": 5000}])
    res = review_tools(match, [note], None).invoke("search_notes", {"query": "羊刀适合什么打法"})
    assert res["retrieval"]["query"] == "羊刀适合什么打法"
    assert res.get("hits") and res["hits"][0]["id"] == "review/test-yangdao"
    assert res["retrieval"]["query_expansions"][0]["name"] == "鬼索的狂暴之刃"


def test_search_notes_resolves_nickname_for_hypothetical():
    notes = load_review_notes(Path("nonexistent"))
    match = Match(match_id="116932148", server="BGP2", patch="16.23.840.6595", queue_id=420,
                  player_id=1, comparison_id=6, player_champion_id=31, opponent_champion_id=2,
                  player_position="TOP", opponent_position="TOP",
                  frames=[{"minute": 15, "player_gold": 7000, "opponent_gold": 7200}])
    res = review_tools(match, notes, None).invoke("search_notes", {"query": "如果对位剑魔怎么打？"})
    assert res.get("matchup_focus") is True
    assert res["retrieval"]["matchup_query"]["target_id"] == 266
    assert match.comparison_id == 6
