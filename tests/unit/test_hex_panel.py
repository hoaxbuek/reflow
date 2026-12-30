from contextlib import contextmanager
import types

from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import lcu, sgp
from lol_agent.domain.review import Review
from lol_agent.rag.hex_panel import build_hex_augment_panel
from lol_agent.security.access import identity


class FakeHexStore:
    def __init__(self):
        self.hero_rows = {}

    def available_versions(self):
        return ["16.24", "16.23"]

    def get_meta(self, version):
        assert version == "16.24"
        return {
            "augments": {
                "101": {"name_cn": "测试棱彩", "level": "kPrismatic", "tooltip": "棱彩描述。"},
                "102": {"name_cn": "测试黄金", "level": "kGold", "tooltip": "黄金描述。"},
                "103": {"name_cn": "测试白银", "level": "kSilver", "tooltip": "白银描述。"},
                "3176": {"name_cn": "GoH_PentakillAug_Generic_BlankName", "level": "kGold",
                         "tooltip": "占位卡描述：技能急速提升。"},
            }
        }

    def get_hero_augment_map(self, version, augment_ids):
        return self.hero_rows

    def get_hero_augment_rows(self, version, champion_id):
        return [
            {"id": "101", "winrate": "61.2", "sample": "12000", "lift": "3.5", "rarity": "3", "rank": "1"},
            {"id": "102", "winrate": "50.1", "sample": "9000", "lift": "-0.3", "rarity": "2", "rank": "2"},
            {"id": "103", "winrate": "48.9", "sample": "300000", "lift": "-1.1", "rarity": "1", "rank": "3"},
        ]

    def list_augment_rank(self, version):
        return [
            {"id": "101", "winrate": "55.5", "sample": "1000000", "lift": "4.2"},
            {"id": "102", "winrate": "50.1", "sample": "500000", "lift": "-0.3"},
            {"id": "103", "winrate": "48.9", "sample": "300000", "lift": "-1.1"},
        ]


def _make_match():
    return Review(
        question="x",
        match={
            "match_id": "10001", "server": "HN1", "patch": "16.24.848.5056",
            "queue_id": 2400, "game_mode": "KIWI", "map_id": 12,
            "player_id": 2, "player_champion_id": 114,
            "frames": [{"minute": 5, "player_gold": 3000}],
            "participants": [
                {"participant_id": 1, "champion_id": 202, "team_id": 100, "is_player": False,
                 "augment_ids": [102, 101]},
                {"participant_id": 2, "champion_id": 114, "team_id": 100, "is_player": True,
                 "augment_ids": [101, 102, 3176]},
                {"participant_id": 6, "champion_id": 5, "team_id": 200, "is_player": False,
                 "augment_ids": [103]},
            ],
        },
    ).match


def test_extract_augment_ids_from_lcu_and_sgp():
    p = {"stats": {"playerAugment1": 1134, "playerAugment2": 0, "playerAugment3": 1195,
                   "playerAugment4": None, "playerAugment5": 1336, "playerAugment6": 0}}
    assert lcu.extract_augment_ids(p) == [1134, 1195, 1336]

    merged = sgp.merge_official_loadout(
        [{"participantId": 1, "puuid": "a"}],
        {"participants": [{"participantId": 1, "puuid": "a", "playerAugment1": 1237,
                           "playerAugment2": 0, "playerAugment3": 3018}]},
    )
    assert merged[0]["augment_ids"] == [1237, 3018]


def test_hex_augment_panel_facts_stats_and_name_fallback():
    store = FakeHexStore()
    store.hero_rows = {
        (114, 101): {"winrate": "61.2", "sample": "12000", "lift": "3.5", "tier": "S"},
        (202, 102): {"winrate": "52.0", "sample": "9000", "lift": "1.2", "tier": "A"},
    }
    cherry = [
        {"id": 101, "nameTRA": "客户端棱彩名", "augmentSmallIconPath": "/lol-game-data/assets/ASSETS/a_small.png",
         "augmentLargeIconPath": "/lol-game-data/assets/ASSETS/a_large.png"},
        {"id": 102, "nameTRA": "测试黄金", "augmentSmallIconPath": "../../evil.png",
         "augmentLargeIconPath": "/lol-game-data/assets/ASSETS/b_large.png"},
        {"id": 3176, "nameTRA": "   "},
    ]
    panel = build_hex_augment_panel(_make_match(), store, cherry)

    assert panel["is_hex_mayhem"] is True and panel["version"] == "16.24"
    assert panel["player_champion_short"] == "菲奥娜"
    mine = panel["my_augments"]
    assert [a["id"] for a in mine] == [101, 102, 3176]
    assert [a["order"] for a in mine] == [1, 2, 3]

    a1, a2, a3 = mine
    assert a1["name"] == "客户端棱彩名" and a1["rarity_label"] == "棱彩阶"
    assert a1["tooltip"] == "棱彩描述。"
    assert a1["icon"].startswith("/client/augments/icon?path=") and "%2F" in a1["icon"]
    # 本英雄持有胜率优先，而非全英雄榜 55.5%
    assert a1["stats"]["scope"] == "hero" and a1["stats"]["winrate"] == 61.2
    assert a1["stats"]["sample"] == 12000 and a1["stats"]["tier"] == "S"

    # 路径穿越的图标路径拒绝转为 URL；该英雄无行时回退全英雄口径
    assert a2["icon"] == "" and a2["icon_large"].startswith("/client/augments/icon?path=")
    assert a2["stats"]["scope"] == "global" and a2["stats"]["winrate"] == 50.1

    # 101 与 LCU 都无正式中文名时如实标未命名而不暴露内部代码名
    assert a3["name_official"] is False and "未命名强化" in a3["name"] and "GoH_" not in a3["name"]
    assert a3["stats"] is None

    # 队友拿同强化 102 但英雄是 202 时，用英雄 202 的胜率 52.0%，敌方队排后且 is_player_team 正确
    assert len(panel["teams"]) == 2
    assert panel["teams"][0]["is_player_team"] is True and panel["teams"][1]["is_player_team"] is False
    ally1 = next(p for p in panel["teams"][0]["players"] if p["participant_id"] == 1)
    assert ally1["augments"][0]["id"] == 102 and ally1["augments"][0]["stats"]["winrate"] == 52.0
    enemy_aug = panel["teams"][1]["players"][0]["augments"][0]
    assert enemy_aug["id"] == 103 and enemy_aug["stats"]["scope"] == "global" and enemy_aug["stats"]["winrate"] == 48.9


def test_hex_panel_routes_and_icon_whitelist(tmp_path, monkeypatch):
    match = _make_match()
    monkeypatch.setattr("lol_agent.app.api.load_review_match", lambda *a, **kw: match)

    class FakeHttp:
        def get(self, path):
            return types.SimpleNamespace(status_code=200, content=b"fake-png-bytes")

    class FakeClient:
        http = FakeHttp()

        def get_json(self, path):
            assert path == "/lol-game-data/assets/v1/cherry-augments.json"
            return [{"id": 101, "nameTRA": "客户端棱彩名",
                     "augmentLargeIconPath": "/lol-game-data/assets/ASSETS/a_large.png"}]

    @contextmanager
    def fake_connect(lockfile=None):
        yield FakeClient()

    monkeypatch.setattr("lol_agent.app.api.connect", fake_connect)

    class FakePanelStore(FakeHexStore):
        def get_hero_augment_map(self, version, augment_ids):
            return {(114, 101): {"winrate": "60.06", "sample": "469548", "lift": "3.72", "tier": "S"}}

    monkeypatch.setattr("lol_agent.app.api._HEX_PANEL_STORE", FakePanelStore())

    app = create_app(Settings(tmp_path))
    app.dependency_overrides[identity] = lambda: "local"
    with TestClient(app) as client:
        bad_paths = [
            "/lol-game-data/assets/../config.png",
            "/lol-game-data/assets/ASSETS/a.svg",
            "/etc/passwd.png",
            "https://evil.example/x.png",
        ]
        for p in bad_paths:
            assert client.get("/client/augments/icon", params={"path": p}).status_code == 400

        ok_icon = client.get("/client/augments/icon", params={"path": "/lol-game-data/assets/ASSETS/a.png"})
        assert ok_icon.status_code == 200 and ok_icon.headers["content-type"] == "image/png"
        assert ok_icon.content == b"fake-png-bytes"

        r = client.get("/client/matches/10001/augments")
        assert r.status_code == 200
        body = r.json()
        assert body["is_hex_mayhem"] is True and len(body["my_augments"]) == 3
        assert body["my_augments"][0]["name"] == "客户端棱彩名"
        assert body["my_augments"][0]["stats"]["winrate"] == 60.06


def test_picked_augments_integrated_into_search_notes_and_citations(tmp_path, monkeypatch):
    from lol_agent.core.config import Settings, ContextConfig
    from lol_agent.domain.game_mode import mode_review_context, mode_statement
    from lol_agent.features.review.analysis import _source_groups
    from lol_agent.features.review.citations import answer_citations, grounded_quantities, valid_inline_citations
    from lol_agent.features.review.context import evidence_refs
    from lol_agent.features.review.context_packet import ContextPacket
    from lol_agent.features.review.service import Service
    from lol_agent.rag.hex_panel import format_picked_augments_text
    from lol_agent.tools import registry as reg

    st = FakeHexStore()
    st.hero_rows = {(114, 101): {"winrate": "61.2", "sample": "12000", "lift": "3.5", "tier": "S"}}
    monkeypatch.setattr(reg, "HEX101_STORE", st)

    m = _make_match()
    sec_id = f"{m.match_id}@picked-augments"
    text = format_picked_augments_text(m, st)
    assert "本局已选强化·官方事实" in text and "测试棱彩" in text and "61.2%" in text and "非本局" in text
    assert "[" not in text and "]" not in text

    info = {"key": "aram", "name": "海克斯大乱斗", "label": "大乱斗模式"}
    assert "不要再说未核对本局强化" in mode_statement(info, "aram_mayhem", picked_augments=True)
    assert "未核对强化" in mode_statement(info, "aram_mayhem", picked_augments=False)
    assert "已选强化槽位已读取" in mode_review_context(m, info, "aram_mayhem")["text"]

    # 峡谷或无 augment_ids 时完全不产生该来源块
    m_empty = Review(question="x", match={**m.model_dump(), "participants": [
        {**p.model_dump(), "augment_ids": []} for p in m.participants
    ]}).match
    assert format_picked_augments_text(m_empty, st) == ""

    svc = Service(Settings(tmp_path))
    svc.chat = None
    try:
        tools = reg.review_tools(m, svc.notes, None)
        for q in ("这局我的输出和走位该怎么复盘？", "这局我该选什么海克斯强化？"):
            r = tools.invoke("search_notes", {"query": q})
            assert r.get("sources", {}).get(sec_id) == text
            assert r.get("situation_sections", {}).get(sec_id) == text
            assert sec_id in evidence_refs(r)

            state_ev = {"tool": "search_notes", "status": "ok", **r}
            msrc, rsrc = _source_groups({"request": {"question": q}, "evidence": [state_ev]})
            assert msrc[sec_id] == text

            answer = f"本局第1选选了测试棱彩，菲奥娜持有胜率 61.2%，该胜率只是版本聚合 [{sec_id}]"
            assert valid_inline_citations(answer, {sec_id}, required=True)
            assert grounded_quantities(answer, {sec_id: text}, {sec_id})

            state = {"request": Review(question=q, match=m.model_dump()).model_dump(),
                     "evidence": [state_ev], "answer": answer}
            cits = answer_citations(state)
            assert any(c["id"] == sec_id for c in cits)

            pkt = ContextPacket.build(ContextConfig(match_tokens=4600, rag_tokens=5200, system_tokens=3400),
                                      "sys", state, msrc, rsrc, profile="quick")
            assert sec_id in pkt.sources
    finally:
        svc.close()
