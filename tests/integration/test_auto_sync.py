from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from unittest.mock import Mock

from lol_agent.app import assistant
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn import timeline, timeline_cache
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.security.identity import user_key


def test_sync_archives_every_original_frame_once_per_account(tmp_path, monkeypatch):
    settings = Settings(tmp_path)
    client = Mock()
    client.account.return_value = "player"
    client.history.return_value = [{"game_id": 42}]
    player = {"participantId": 1, "teamId": 100}
    game = {"participants": [player]}
    frames = [{"timestamp": 0}, {"timestamp": 60012, "participantFrames": {"1": {"xp": 12}}},
              {"timestamp": 79521, "events": [{"type": "CHAMPION_KILL", "timestamp": 71234}]}]
    client.timeline.return_value = game, player, frames
    monkeypatch.setattr(timeline, "connect", lambda _: nullcontext(client))
    assert timeline.sync_recent(settings, "one") == 1
    assert timeline.sync_recent(settings, "one") == 0
    assert timeline.load_timeline(settings, "one")[1] == frames
    client.timeline.assert_called_once()
    client.account.return_value = "second-account"
    assert timeline.sync_recent(settings, "one") == 1
    with timeline_cache.archive(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM timeline_frames").fetchone() == (6,)


def test_timeline_cache_enables_wal_and_survives_concurrent_writers(tmp_path):
    with timeline_cache.archive(tmp_path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] >= 5000

    def write(index):
        metadata = {"game_id": str(index), "player_id": 1, "participants": []}
        frames = [{"timestamp": 60_000, "participantFrames": {}, "events": []}]
        with timeline_cache.archive(tmp_path) as db:
            return timeline_cache.save_timeline(db, user_key("audit\0player"), metadata, frames)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(write, range(24)))
    with timeline_cache.archive(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM timeline_games").fetchone() == (24,)


def test_watch_recovers_and_announces_new_match(monkeypatch):
    stop = Mock()
    stop.is_set.side_effect = [False] * 4 + [True]
    notify = Mock()
    monkeypatch.setattr(assistant, "sync_recent", Mock(side_effect=[ClientError("离线"), 3, 0, 1]))
    assistant.watch(None, "local", None, stop, notify)
    assert [call.args[0] for call in notify.call_args_list] == [
        "等待客户端：离线", "逐分钟时间线同步就绪，新增 3 场。", "逐分钟时间线同步就绪，新增 1 场。"]


def test_cached_review_falls_back_when_lcu_match_details_expire(tmp_path, monkeypatch):
    client = Mock()
    client.account.return_value = "player"
    client.get.side_effect = ClientError("客户端未提供该数据")
    monkeypatch.setattr(timeline, "connect", lambda _: nullcontext(client))
    roster = [
        {"participantId": 1, "teamId": 100, "championId": 103},
        {"participantId": 6, "teamId": 200, "championId": 99},
    ]
    metadata = {"game_id": "42", "player_id": 1, "participants": roster, "platformId": "HN1"}
    frames = [{"timestamp": 900_000, "participantFrames": {"1": {"totalGold": 5200}, "6": {"totalGold": 4900}}}]
    with timeline_cache.archive(tmp_path) as db:
        assert timeline_cache.save_timeline(db, user_key("audit\0player"), metadata, frames)

    match = timeline.load_review_match(Settings(tmp_path), "audit", game_id="42", opponent_id=6)
    assert match.lane_gold(15) == 300
    assert match.opponent_performance is None
    client.timeline.assert_not_called()
