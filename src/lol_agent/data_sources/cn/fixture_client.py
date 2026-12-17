"""Deterministic LCU fixture client for offline replay.

Recorded JSON responses live in a fixture directory. FixtureLeagueClient
reuses LeagueClient's parsing (account/history/timeline/match) and only
replaces the HTTP transport, so the offline pipeline exercises the same
code paths as a live League Client.
"""
import copy
import json
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

from lol_agent.data_sources.cn.lcu import ClientError, LeagueClient


class FixtureLeagueClient(LeagueClient):
    def __init__(self, root, live_file=None):
        self.root = Path(root)
        self._documents = {}
        self.live_file = live_file
        self.manifest = self._document("manifest.json")

    def _document(self, relative):
        if relative not in self._documents:
            try:
                path = self.root / relative
                data = json.loads(path.read_text("utf-8"))
            except (OSError, ValueError):
                raise ClientError(f"录制夹具缺少或无法解析文件：{relative}") from None
            self._documents[relative] = data
        return self._documents[relative]

    def _file_for(self, section, game_id, default_dir):
        files = self.manifest.get(section) or {}
        relative = files.get(str(game_id)) or f"{default_dir}/{game_id}.json"
        if not (self.root / relative).is_file():
            raise ClientError(f"客户端未提供该数据：录制夹具缺少对局 {game_id}。")
        return relative

    def get_json(self, path, **params):
        return self.get(path, **params)

    def live_game(self):
        relative = self.live_file or self.manifest.get("live_file") or "live/ingame.json"
        document = self._document(relative)
        if not isinstance(document, dict):
            raise ClientError("录制夹具的实时对局数据格式无效。")
        phase = document.get("phase")
        if not isinstance(phase, str) or not phase:
            raise ClientError("录制夹具缺少实时对局阶段。")
        return {
            "phase": phase,
            "session": copy.deepcopy(document.get("session")),
            "allgamedata": copy.deepcopy(document.get("allgamedata")),
        }

    def get(self, path, **params):
        if path == "/lol-summoner/v1/current-summoner":
            return copy.deepcopy(self._document(self.manifest.get("account_file", "account.json")))
        if path.startswith("/lol-match-history/v1/products/lol/"):
            parts = path.rstrip("/").split("/")
            if len(parts) < 7 or parts[-1] != "matches":
                raise ClientError("客户端未提供该数据。请确认已进入大厅、对局存在且该版本支持查询。")
            account = self.account()
            if unquote(parts[-2]) != account:
                raise ClientError("客户端未提供该数据。请确认已进入大厅、对局存在且该版本支持查询。")
            data = self._document(self.manifest.get("history_file", "history.json"))
            container = data.get("games") if isinstance(data, dict) else None
            games = container.get("games") if isinstance(container, dict) else container
            if not isinstance(games, list):
                raise ClientError("录制夹具的战绩列表格式无效。")
            try:
                start = int(params.get("begIndex", 0))
                end = int(params.get("endIndex", len(games) - 1))
            except (TypeError, ValueError):
                raise ClientError("客户端战绩查询参数无效。") from None
            selected = games[max(0, start):max(0, end + 1)] if start >= 0 and end >= start else []
            return {"games": {"games": copy.deepcopy(selected)}}
        if path.startswith("/lol-match-history/v1/games/"):
            game_id = path.rsplit("/", 1)[-1]
            return copy.deepcopy(self._document(self._file_for("game_files", game_id, "games")))
        if path.startswith("/lol-match-history/v1/game-timelines/"):
            game_id = path.rsplit("/", 1)[-1]
            return copy.deepcopy(self._document(self._file_for("timeline_files", game_id, "timelines")))
        raise ClientError("客户端未提供该数据。请确认已进入大厅、对局存在且该版本支持查询。")


@contextmanager
def connect_fixture(root):
    yield FixtureLeagueClient(root)
