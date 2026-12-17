"""Local adapter for Riot's Replay API on the game process."""

from contextlib import contextmanager
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, sleep

import httpx

from lol_agent.data_sources.cn.lcu import riot_loopback_tls


MAX_CLIP_BYTES = 64 * 1024 * 1024
_operation = Lock()


class ReplayClientError(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@contextmanager
def connect_replay(*, exclusive: bool = False):
    if exclusive and not _operation.acquire(blocking=False):
        raise ReplayClientError(409, "回放正在处理另一条指令，请稍后重试。")
    try:
        with httpx.Client(base_url="https://127.0.0.1:2999", timeout=3,
                          verify=riot_loopback_tls(), trust_env=False) as http:
            yield ReplayClient(http)
    finally:
        if exclusive:
            _operation.release()


class ReplayClient:
    def __init__(self, http: httpx.Client):
        self.http = http

    def _request(self, resource: str, data: dict | None = None) -> dict:
        try:
            route = f"/replay/{resource}"
            response = self.http.get(route) if data is None else self.http.post(route, json=data)
        except httpx.RequestError:
            raise ReplayClientError(503, "无法连接本机回放。请开启 Replay API 并打开一场回放。") from None
        if response.status_code == 404:
            raise ReplayClientError(503, "当前游戏窗口未开放 Replay API，请检查设置并重新打开回放。")
        if not response.is_success:
            raise ReplayClientError(502, f"回放客户端返回 HTTP {response.status_code}。")
        if data is not None:
            return {}
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise ReplayClientError(502, "回放客户端返回了无法识别的数据。")
        return payload

    def playback(self) -> dict:
        data = self._request("playback")
        for key in ("time", "length", "speed"):
            value = data.get(key)
            if type(value) not in (float, int) or not isfinite(value):
                raise ReplayClientError(502, "回放客户端未返回有效的播放信息。")
        if type(data.get("paused")) is not bool or data["length"] <= 0:
            raise ReplayClientError(502, "回放客户端未返回有效的播放信息。")
        return data

    def recording(self) -> bool:
        state = self._request("recording").get("recording")
        if type(state) is not bool:
            raise ReplayClientError(502, "回放客户端未返回有效的录制状态。")
        return state

    def _ready(self, end: float) -> dict:
        playback = self.playback()
        if end > playback["length"]:
            raise ReplayClientError(422, "所选时间超出了当前回放的时长。")
        if playback.get("seeking") or self.recording():
            raise ReplayClientError(409, "当前回放正在跳转或录制，请稍后重试。")
        return playback

    def seek(self, seconds: float) -> None:
        self._ready(seconds)
        self._request("playback", {"time": seconds, "paused": True})

    def record(self, start: int, duration: int, directory: Path) -> bytes:
        previous = self._ready(start + duration)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="clip-", dir=directory) as output:
                return self._record_clip(start, duration, Path(output).resolve(), previous)
        except OSError:
            raise ReplayClientError(502, "无法读取或清理本次录制的短片。") from None

    def _record_clip(self, start: int, duration: int, output: Path, previous: dict) -> bytes:
        requested_recording = False
        completed = False
        try:
            self._request("playback", {"paused": False, "speed": 1})
            requested_recording = True
            self._request("recording", {
                "recording": True,
                "path": str(output),
                "codec": "webm",
                "startTime": start,
                "endTime": start + duration,
                "framesPerSecond": 24,
                "enforceFrameRate": True,
                "lossless": False,
            })
            started_at = monotonic()
            deadline = started_at + 30 + 2 * duration
            while monotonic() < deadline:
                if not self.recording():
                    # The game names the file inside the supplied directory.
                    for clip in output.glob("*.webm"):
                        if clip.resolve().parent != output:
                            continue
                        with clip.open("rb") as stream:
                            data = stream.read(MAX_CLIP_BYTES + 1)
                        if len(data) > MAX_CLIP_BYTES:
                            raise ReplayClientError(413, "录制文件过大，请缩短片段后重试。")
                        if data.startswith(b"\x1a\x45\xdf\xa3"):
                            completed = True
                            return data
                    if monotonic() - started_at > 8:
                        raise ReplayClientError(502, "客户端没有生成可读取的 WebM 短片。")
                sleep(0.5)
            raise ReplayClientError(504, "回放录制超时，请缩短片段后重试。")
        finally:
            if requested_recording and not completed:
                try:
                    if self.recording():
                        self._request("recording", {"recording": False})
                except ReplayClientError:
                    pass
            try:
                self._request("playback", {key: previous[key] for key in ("time", "paused", "speed")})
            except ReplayClientError:
                pass
