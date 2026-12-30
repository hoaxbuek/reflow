from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn import sgp, timeline, timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.security.identity import user_key


def _summary_game():
    # 与线上 SGP SUMMARY 结构一致的扁平 participants：位置字段为官方 teamPosition/individualPosition。
    rows = [
        (1, 100, 31, "JUNGLE", "TOP"),
        (2, 100, 126, "JUNGLE", "JUNGLE"),
        (3, 100, 517, "MIDDLE", "MIDDLE"),
        (4, 100, 18, "BOTTOM", "BOTTOM"),
        (5, 100, 53, "BOTTOM", "UTILITY"),
        (6, 200, 2, "JUNGLE", "TOP"),
        (7, 200, 9, "JUNGLE", "JUNGLE"),
        (8, 200, 84, "TOP", "MIDDLE"),
        (9, 200, 145, "BOTTOM", "BOTTOM"),
        (10, 200, 111, "BOTTOM", "UTILITY"),
    ]
    return {
        "gameId": 116932148,
        "participants": [
            {"participantId": pid, "teamId": team, "championId": champ, "puuid": f"puuid-{pid}",
             "teamPosition": pos, "individualPosition": pos, "lane": lane, "role": "NONE"}
            for pid, team, champ, lane, pos in rows
        ],
    }


def _lcu_game():
    sg = _summary_game()
    parts = []
    for sp in sg["participants"]:
        pid = sp["participantId"]
        parts.append({
            "participantId": pid, "teamId": sp["teamId"], "championId": sp["championId"],
            "timeline": {"lane": sp["lane"], "role": sp["role"]},
            "stats": {"goldEarned": 10000, "kills": 1, "deaths": 2, "assists": 3},
        })
    identities = [{"participantId": sp["participantId"], "player": {"puuid": sp["puuid"]}}
                  for sp in sg["participants"]]
    return {"gameId": 116932148, "platformId": "BGP2", "gameVersion": "16.23.840.6595", "queueId": 420,
            "gameMode": "CLASSIC", "mapId": 11, "participants": parts, "participantIdentities": identities}


def _frames():
    return [
        {"timestamp": 600_000, "events": [],
         "participantFrames": {str(i): {"totalGold": 6000 + i} for i in range(1, 11)}},
        {"timestamp": 900_000, "events": [],
         "participantFrames": {str(i): {"totalGold": (7000 if i == 1 else 7200 if i == 6 else 7100)}
                               for i in range(1, 11)}},
    ]


class FakeLcu:
    def __init__(self, platform="BGP2"):
        self.platform = platform
        self.tokens = ["tok-1"]

    def account(self):
        return "puuid-1"

    def get(self, path, **params):
        if path == "/entitlements/v1/token":
            tok = self.tokens.pop(0) if len(self.tokens) > 1 else self.tokens[0]
            return {"accessToken": tok}
        if path == "/lol-rso-auth/v1/authorization":
            return {"currentPlatformId": self.platform}
        if path.startswith("/lol-match-history/v1/games/"):
            return _lcu_game()
        raise ClientError("客户端未提供该数据")


def test_fetch_match_summary_uses_allowlisted_sgp_url_and_entitlements_bearer(monkeypatch):
    calls = []

    def fake_get(url, token):
        calls.append((url, token))
        return 200, {"json": _summary_game()}

    monkeypatch.setattr(sgp, "_http_get", fake_get)
    result = sgp.fetch_match_summary(FakeLcu(), 116932148)
    assert result["gameId"] == 116932148
    assert calls == [(
        "https://bgp2-k8s-sgp.lol.qq.com:21019/match-history-query/v1/products/lol/BGP2_116932148/SUMMARY",
        "tok-1",
    )]


def test_fetch_match_summary_refreshes_token_once_on_401(monkeypatch):
    client = FakeLcu()
    client.tokens = ["tok-old", "tok-new"]
    seen_tokens = []

    def fake_get(url, token):
        seen_tokens.append(token)
        if token == "tok-old":
            return 401, None
        return 200, {"json": _summary_game()}

    monkeypatch.setattr(sgp, "_http_get", fake_get)
    assert sgp.fetch_match_summary(client, 116932148) is not None
    assert seen_tokens == ["tok-old", "tok-new"]


def test_sgp_rejects_unknown_platform_and_non_allowlisted_host(monkeypatch):
    real_http_get = sgp._http_get
    called = []
    monkeypatch.setattr(sgp, "_http_get", lambda url, token: called.append(url) or (200, {}))
    assert sgp.fetch_match_summary(FakeLcu(platform="UNKNOWN"), 116932148) is None
    assert called == []
    assert sgp.fetch_match_summary(Mock(), 116932148) is None
    with pytest.raises(ValueError):
        real_http_get("https://evil.example.com/match", "secret-token")


def test_real_http_get_passes_allowlisted_k8s_host_and_sends_bearer(monkeypatch):
    seen = []

    class FakeHttp:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            seen.append((url, headers, self.kwargs))
            return Mock(status_code=200, json=lambda: {"json": {"gameId": 1}})

    monkeypatch.setattr(sgp.httpx, "Client", FakeHttp)
    status, data = sgp._http_get(
        "https://bgp2-k8s-sgp.lol.qq.com:21019/match-history-query/v1/products/lol/BGP2_1/SUMMARY", "tok-x")
    assert status == 200 and data == {"json": {"gameId": 1}}
    url, headers, kw = seen[0]
    assert headers["Authorization"] == "Bearer tok-x"
    assert "auth" not in kw and kw["trust_env"] is False and kw["follow_redirects"] is False


def test_load_review_match_merges_sgp_positions_and_persists_official_lane(tmp_path, monkeypatch):
    game, frames = _lcu_game(), _frames()
    sg = _summary_game()

    class Client(FakeLcu):
        def timeline(self, game_id, account=None):
            return game, game["participants"][0], frames

    monkeypatch.setattr(timeline, "connect", lambda _: nullcontext(Client()))
    monkeypatch.setattr(sgp, "_http_get", lambda url, token: (200, {"json": sg}))

    settings = Settings(tmp_path)
    match = timeline.load_review_match(settings, "local", game_id="116932148")
    assert match.player_position == "TOP"
    assert match.comparison_id == 6
    assert match.opponent_champion_id == 2
    assert match.opponent_position == "TOP"
    assert match.lane_gold(15) == -200

    owner = user_key("local\0puuid-1")
    with timeline_cache.archive(tmp_path) as db:
        cached_meta, _ = timeline_cache.read_timeline(db, owner, "116932148")
    assert cached_meta["position"] == "TOP"
    pos_by_pid = {p["participantId"]: p.get("teamPosition") for p in cached_meta["participants"]}
    assert pos_by_pid[1] == "TOP" and pos_by_pid[6] == "TOP" and pos_by_pid[8] == "MIDDLE"

    # 离线缓存读取同样拿到官方位置与对位，无需再次联网。
    monkeypatch.setattr(timeline, "connect", lambda _: (_ for _ in ()).throw(ClientError("客户端离线")))
    offline_match = timeline.load_cached_review_match_for_user(settings, "local", "116932148")
    assert offline_match.comparison_id == 6 and offline_match.player_position == "TOP"


def test_sgp_unavailable_falls_back_without_timeline_lane_guessing(tmp_path, monkeypatch):
    game, frames = _lcu_game(), _frames()

    class Client(FakeLcu):
        def timeline(self, game_id, account=None):
            return game, game["participants"][0], frames

    monkeypatch.setattr(timeline, "connect", lambda _: nullcontext(Client()))
    monkeypatch.setattr(sgp, "_http_get", lambda url, token: (404, None))

    match = timeline.load_review_match(Settings(tmp_path), "local", game_id="116932148")
    assert match.player_position is None
    assert match.comparison_id is None
    assert match.opponent_champion_id is None
    # 未知对位时不伪造对位经济差，但个人分钟经济快照照常保留。
    assert match.lane_gold(15) is None and match.frames[0].player_gold == 6001
