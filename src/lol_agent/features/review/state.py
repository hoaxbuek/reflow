from typing import TypedDict


class ReviewState(TypedDict, total=False):
    request: dict
    trace: str
    user: str
    plan: list[str]
    step: int
    call: dict
    evidence: list[dict]
    replay_clip: dict | None
    answer: str
    history: list[dict]
    history_summary: list[dict]
    previous_task_note: dict | None
    cancelled: bool
    direct: bool
    route: dict | None
