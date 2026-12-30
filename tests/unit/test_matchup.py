from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.rag.matchup import matchup_entries
from lol_agent.rag.retrieval import Note, load_review_notes


def notes():
    return [
        Note(id="role/top/pair-both", patch="25.21", title="同时命中双方", source="https://example.com/both",
             text="甲乙双方对位资料", champions=[114, 58]),
        Note(id="role/top/pair-one", patch="25.21", title="只命中一方", source="https://example.com/one",
             text="只针对剑姬的资料", champions=[114]),
        Note(id="role/top/pair-general", patch="general", title="通用一方", source="https://example.com/general",
             text="通用对位原则", champions=[58]),
        Note(id="review/guide/unrelated", patch="general", title="没有英雄标签", source="https://example.com/none",
             text="与英雄无关的资料"),
        Note(id="role/top/other", patch="25.21", title="无关英雄", source="https://example.com/other",
             text="其他英雄", champions=[999]),
    ]


def test_both_sides_rank_first():
    entries = matchup_entries(notes(), 114, 58, patch="25.21")
    assert [entry["id"] for entry in entries] == ["role/top/pair-both", "role/top/pair-one", "role/top/pair-general"]
    assert entries[0]["champions"] == [114, 58]


def test_single_side_and_limit():
    entries = matchup_entries(notes(), 58, None, limit=1, patch="25.21")
    assert [entry["id"] for entry in entries] == ["role/top/pair-general"]
    assert matchup_entries(notes(), None, 999, patch="25.21")[0]["id"] == "role/top/other"


def test_other_patch_is_excluded_and_unknown_patch_uses_general_notes():
    all_notes = notes()
    for patch in ("25.22.351.82", "unknown", None):
        result = matchup_entries(all_notes, 114, 58, patch=patch)
        assert [entry["id"] for entry in result] == ["role/top/pair-general"]
    result = matchup_entries(all_notes, 114, 58, patch="25.21.351.82")
    assert result[0]["id"] == "role/top/pair-both"


def test_no_champion_means_no_match():
    assert matchup_entries(notes(), None, None) == []
    assert matchup_entries(notes(), 12345, 54321) == []


def test_real_knowledge_base_is_tagged():
    library = load_review_notes(None)
    entries = matchup_entries(library, 114, 58, patch="25.21")
    ids = [item["id"] for item in entries]
    # 手写的剑姬对鳄鱼笔记必须存在；生成的矩阵笔记可与其并列。
    assert "role/top/guide-fiora-renekton" in ids
    # 镜像层让单侧查询也有英雄专属资料。
    single = matchup_entries(library, 114, None, patch="25.21")
    assert [item["id"] for item in single] == ["matchup/TOP/mirror-114"]


def test_matchup_router_returns_entries(tmp_path):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path),
                                  "LOL_API_TOKENS": '{"reader":"read-token"}'})
    headers = {"Authorization": "Bearer read-token"}
    with TestClient(create_app(settings)) as client:
        empty = client.get("/knowledge/matchup", headers=headers)
        assert empty.status_code == 200
        assert empty.json() == {"count": 0, "entries": []}

        found = client.get("/knowledge/matchup?player_champion_id=114&opponent_champion_id=58&patch=25.21.123",
                           headers=headers)
        assert found.status_code == 200, found.text
        payload = found.json()
        # 手写对位笔记 + 生成的矩阵笔记 + 剑姬镜像笔记共同命中。
        assert payload["count"] == 3
        ids = [entry["id"] for entry in payload["entries"]]
        assert "role/top/guide-fiora-renekton" in ids
        assert "matchup/TOP/mirror-114" in ids
        assert payload["champions"] == {"player": 114, "opponent": 58}
        old = client.get("/knowledge/matchup?player_champion_id=114&opponent_champion_id=58&patch=25.22",
                         headers=headers)
        assert old.status_code == 200
        # 生成层 patch 为 general，任何版本仍可见；手写的 25.21 专属笔记被版本过滤。
        old_ids = [entry["id"] for entry in old.json()["entries"]]
        assert "role/top/guide-fiora-renekton" not in old_ids
        assert old_ids

        assert client.get("/knowledge/matchup?player_champion_id=114").status_code == 401
        assert client.get("/knowledge/matchup?player_champion_id=0", headers=headers).status_code == 422
