import json
from pathlib import Path

from pydantic import BaseModel, Field

from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.domain.review import Match


class TimelineExport(BaseModel):
    game_id: str | int
    player_id: int
    platformId: str | None = None
    gameVersion: str | None = None
    queueId: int | None = None
    gameMode: str | None = None
    mapId: int | None = None
    gameType: str | None = None
    participants: list[dict] = Field(min_length=1)
    frames: list[dict] = Field(min_length=1)


def load_match(path: Path, opponent_id: int | None = None) -> Match:
    """Read a normalized Match, a web review export, or a raw timeline export."""
    limit = 16 * 1024 * 1024
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("对局文件超过 16 MB")
    payload = json.loads(data)
    if isinstance(payload, dict) and "game_id" in payload:
        export = TimelineExport.model_validate(payload)
        players = [p for p in export.participants if p.get("participantId") == export.player_id]
        if len(players) != 1:
            raise ValueError("时间线中无法唯一确认当前玩家")
        return review_match({"gameId": export.game_id, "participants": export.participants,
                             "platformId": export.platformId, "gameVersion": export.gameVersion,
                             "queueId": export.queueId, "gameMode": export.gameMode,
                             "mapId": export.mapId, "gameType": export.gameType},
                            players[0], export.frames, opponent_id, allow_solo=True)
    if opponent_id is not None:
        raise ValueError("选择敌方编号需要导入含参赛者列表的时间线文件")
    if isinstance(payload, dict) and "match" in payload:
        payload = payload["match"]
    return Match.model_validate(payload)
