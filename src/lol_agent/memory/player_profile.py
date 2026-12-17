from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import Field, field_validator

from lol_agent.domain.review import Input, Position


PLAYER_PROFILE = "player_profile"
MatchRef = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[\w-]+$")]


class RecurringIssue(Input):
    summary: str = Field(min_length=1, max_length=120)
    match_ids: list[MatchRef] = Field(min_length=2, max_length=5)

    @field_validator("match_ids")
    @classmethod
    def distinct_matches(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("请填写互不重复的对局编号")
        return values


class PlayerProfile(Input):
    preferred_position: Position | None = None
    answer_style: Literal["brief", "detailed"] | None = None
    recurring_issues: list[RecurringIssue] = Field(default_factory=list, max_length=3)


class ProfileRecord(Input):
    profile: PlayerProfile = Field(default_factory=PlayerProfile)
    source: Literal["user_confirmed"] | None = None
    updated_at: datetime | None = None


class PlayerProfiles:
    def __init__(self, transaction, *, mysql: bool = False):
        self.transaction = transaction
        table = "reflow_memory_facts" if mysql else "facts"
        marker = "%s" if mysql else "?"
        self._select = f"SELECT value,updated_at FROM {table} WHERE user_key={marker} AND name={marker}"
        self._delete = f"DELETE FROM {table} WHERE user_key={marker} AND name={marker}"
        stamp = "UTC_TIMESTAMP(6)" if mysql else "CURRENT_TIMESTAMP"
        self._upsert = (
            f"INSERT INTO {table}(user_key,name,value,updated_at) VALUES({marker},{marker},{marker},{stamp}) "
            + ("ON DUPLICATE KEY UPDATE value=%s, updated_at=UTC_TIMESTAMP(6)" if mysql
               else "ON CONFLICT(user_key,name) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at")
        )
        self.mysql = mysql

    def _read(self, cursor, owner: str) -> ProfileRecord:
        cursor.execute(self._select, (owner, PLAYER_PROFILE))
        row = cursor.fetchone()
        if row is None:
            return ProfileRecord()
        raw, stamp = row
        if isinstance(stamp, str):
            stamp = datetime.fromisoformat(stamp)
        return ProfileRecord(profile=PlayerProfile.model_validate_json(raw), source="user_confirmed",
                             updated_at=stamp.replace(tzinfo=timezone.utc))

    def get(self, owner: str) -> ProfileRecord:
        with self.transaction() as cursor:
            return self._read(cursor, owner)

    def put(self, owner: str, profile: PlayerProfile) -> ProfileRecord:
        raw = profile.model_dump_json()
        params = (owner, PLAYER_PROFILE, raw, raw) if self.mysql else (owner, PLAYER_PROFILE, raw)
        with self.transaction() as cursor:
            cursor.execute(self._upsert, params)
            return self._read(cursor, owner)

    def forget(self, owner: str) -> None:
        with self.transaction() as cursor:
            cursor.execute(self._delete, (owner, PLAYER_PROFILE))
