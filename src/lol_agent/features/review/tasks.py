from typing import Literal

from pydantic import BaseModel

from lol_agent.features.review.context import evidence_refs


class TaskState(BaseModel):
    status: Literal["running", "waiting_approval", "completed", "partial", "blocked", "cancelled", "failed"]
    match_id: str | None
    plan: list[str]
    attempted_steps: list[str]


class TaskFinding(BaseModel):
    source: str | None = None
    text: str


class TaskBlocker(BaseModel):
    code: str
    detail: str
    tool: str | None = None


class TaskAction(BaseModel):
    kind: str
    tool: str | None = None
    approval_id: str | None = None


class TaskNote(BaseModel):
    task_state: TaskState
    conclusion: list[TaskFinding]
    blocker: list[TaskBlocker]
    action: list[TaskAction]


def summarize_task(state: dict, pending: list[dict], *, error_type: str | None = None,
                   active: bool = False) -> TaskNote | None:
    request = state.get("request") or {}
    plan = state.get("plan") or request.get("plan") or []
    if not (len(plan) > 1 or request.get("review_plan") or request.get("training_goal") or pending):
        return None

    attempted = []
    findings = {}
    blockers = []
    actions = []
    for item in state.get("evidence", []):
        tool = item["tool"]
        attempted.append(tool)
        if item["status"] == "ok":
            findings.update((source, text) for source, text in evidence_refs(item).items() if text)
        elif item["status"] in {"failed", "no_data"}:
            code = "tool_failed" if item["status"] == "failed" else "missing_evidence"
            blockers.append(TaskBlocker(code=code, tool=tool, detail=item.get("error", "本步未取得所需证据。")[:280]))
            actions.append(TaskAction(kind="retry_tool" if code == "tool_failed" else "provide_evidence", tool=tool))
    conclusion = [TaskFinding(source=source, text=text[:240]) for source, text in list(findings.items())[:5]]
    if state.get("training_goal_saved") is not None:
        text = "训练目标已保存。" if state["training_goal_saved"] else "玩家选择跳过保存训练目标。"
        conclusion.append(TaskFinding(text=text))

    if error_type:
        status = "failed"
        blockers.append(TaskBlocker(code="execution_error", detail=error_type))
        actions = [TaskAction(kind="retry_review")]
    elif state.get("cancelled"):
        status = "cancelled"
        actions = []
    elif pending:
        status = "waiting_approval"
        blockers.insert(0, TaskBlocker(code="approval_required", detail=pending[0]["kind"]))
        actions = [TaskAction(kind=item["kind"], approval_id=item["approval_id"]) for item in pending]
    elif active:
        status = "running"
        actions = [TaskAction(kind="continue_review" if len(attempted) < len(plan) else "interpret_evidence")]
    else:
        if len(attempted) < len(plan):
            blockers.append(TaskBlocker(code="step_limit", detail="当前执行额度未覆盖全部计划步骤。"))
            actions.append(TaskAction(kind="continue_review"))
        status = ("partial" if findings else "blocked") if blockers else "completed"

    match = request.get("match") or {}
    return TaskNote(task_state=TaskState(status=status, match_id=match.get("match_id"), plan=plan,
                                        attempted_steps=attempted),
                    conclusion=conclusion, blocker=blockers, action=actions)
