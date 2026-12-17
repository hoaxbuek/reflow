from uuid import uuid4

from lol_agent.data_sources.cn.timeline import cached_timeline
from lol_agent.data_sources.cn.lcu import ClientError, connect, find_opponent, position
from lol_agent.features.training.models import (
    METRIC_LABELS, METRIC_UNITS, CsGoal, CsSample, TrainingGoalRequest,
    death_count, minute_ten, started_ms, total_cs, total_gold,
)
from lol_agent.security.identity import user_key

_MATCH_COUNT = 3
_HISTORY_LIMIT = 20


def goal_key(user: str, account: str) -> str:
    """结构化训练目标：按访问用户 + 当前游戏账号隔离。"""
    return user_key(f"{user}\0{account}")


def training_note_key(user: str) -> str:
    """AI 教练保存的自由文本目标备注；沿用旧槽位，与结构化指标目标分开。"""
    return user_key(user)


def _goal_summary(goal: CsGoal) -> str:
    label, unit = METRIC_LABELS[goal.metric], METRIC_UNITS[goal.metric]
    if goal.metric == "deaths":
        return f"整局死亡不超过 {goal.threshold} 次（基准局 {goal.baseline.game_id}）"
    return (f"10 分钟{label}较对位最多落后 {goal.threshold} {unit}"
            f"（基准局 {goal.baseline.game_id}）")


def current_goal_summary(settings, memory, user: str) -> str | None:
    """供聊天/CLI 读取当前账号的训练目标；客户端不可用时回退到备注。"""
    raw = None
    try:
        with connect(settings.lockfile) as client:
            raw = memory.goal(goal_key(user, client.account()))
    except (ClientError, OSError):
        raw = None
    if raw:
        try:
            return _goal_summary(CsGoal.model_validate_json(raw))
        except ValueError:
            pass
    note = memory.goal(training_note_key(user))
    return f"AI 备注：{note}" if note else None


def _measure(metric, frame, player_id, opponent_id):
    """按指标读取这一帧的一方或双方数值。"""
    if metric == "cs":
        own = total_cs(frame, player_id)
        other = total_cs(frame, opponent_id) if opponent_id else None
        return own, other
    if metric == "gold":
        own = total_gold(frame, player_id)
        other = total_gold(frame, opponent_id) if opponent_id else None
        return own, other
    return None, None


def _sample(metadata, frames, threshold, *, metric="cs", expected_position=None) -> CsSample:
    player = next((p for p in metadata["participants"]
                   if p.get("participantId") == metadata["player_id"]), {})
    role = position(player)
    result = CsSample(game_id=str(metadata["game_id"]), metric=metric, status="unavailable")
    result.position = role
    if role is None:
        result.reason = "无法确认本局分路"
        return result
    if expected_position and role != expected_position:
        return result

    if metric == "deaths":
        deaths = death_count(frames, metadata["player_id"])
        if deaths is None:
            result.reason = "时间线缺少击杀事件"
            return result
        result.player_value = deaths
        result.delta = deaths
        result.status = "met" if deaths <= threshold else "missed"
        return result

    frame = minute_ten(frames)
    if frame is None:
        result.reason = "缺少 10 分钟快照"
        return result
    result.timestamp_ms = frame["timestamp"]
    result.source = f"{_server(metadata)}:{result.game_id}@{result.timestamp_ms}ms"
    opponent = find_opponent(metadata, player, None, allow_solo=True)
    if opponent is None:
        result.reason = "无法确认敌方同位置选手"
        return result
    own, other = _measure(metric, frame, metadata["player_id"], opponent["participantId"])
    if own is None or other is None:
        result.reason = f"10 分钟快照缺少一方的{METRIC_LABELS[metric]}数据"
        return result
    result.player_value = own
    result.opponent_value = other
    if metric == "cs":
        result.player_cs = own
        result.opponent_cs = other
    result.delta = own - other
    result.status = "met" if result.delta >= -threshold else "missed"
    return result


def _server(metadata) -> str:
    return metadata.get("platformId") or "国服客户端"


def set_training_goal(settings, memory, user: str, request: TrainingGoalRequest) -> CsGoal:
    with connect(settings.lockfile) as client:
        account = client.account()
        history = client.history(_HISTORY_LIMIT, puuid=account)
        baseline = next((row for row in history if str(row["game_id"]) == request.game_id), None)
        start = started_ms(baseline.get("started_at")) if baseline else None
        if start is None:
            raise ValueError("请从近期战绩里选择一场有开局时间的真实对局")
        metadata, frames = cached_timeline(settings, user, client, account, request.game_id)
        sample = _sample(metadata, frames, request.threshold, metric=request.metric)
        if sample.status == "unavailable":
            raise ValueError(f"这局无法设为基准：{sample.reason}")
        goal = CsGoal(baseline=sample, started_ms=start, server=_server(metadata),
                      metric=request.metric, threshold=request.threshold)
        memory.decide(goal_key(user, account), uuid4().hex,
                      "save_training_goal", True, goal.model_dump_json())
        return goal


def training_progress(settings, memory, user: str) -> dict:
    with connect(settings.lockfile) as client:
        account = client.account()
        raw = memory.goal(goal_key(user, account))
        note = memory.goal(training_note_key(user))
        if raw is None:
            return {"goal": None, "matches": [], "required": _MATCH_COUNT, "note": note}
        goal = CsGoal.model_validate_json(raw)
        history = client.history(_HISTORY_LIMIT, puuid=account)
        if not any(str(row["game_id"]) == goal.baseline.game_id for row in history):
            return {"goal": goal, "matches": [], "required": _MATCH_COUNT, "note": note,
                    "notice": "基准局已不在客户端近期 20 场内，无法完整核对紧接着的三场。"}

        newer: dict[str, int] = {}
        unknown_times = 0
        for row in history:
            start = started_ms(row.get("started_at"))
            game_id = str(row["game_id"])
            if start is None:
                unknown_times += 1
            elif start > goal.started_ms and game_id != goal.baseline.game_id:
                newer[game_id] = start

        matches = []
        same_position = 0
        for game_id in sorted(newer, key=newer.__getitem__):
            try:
                metadata, frames = cached_timeline(settings, user, client, account, game_id)
            except ClientError:
                matches.append(CsSample(game_id=game_id, metric=goal.metric, status="unavailable",
                                        reason="客户端未提供时间线"))
                continue
            if _server(metadata).casefold() != goal.server.casefold():
                continue
            sample = _sample(metadata, frames, goal.threshold, metric=goal.metric,
                             expected_position=goal.baseline.position)
            if sample.position is not None and sample.position != goal.baseline.position:
                continue
            matches.append(sample)
            if sample.position == goal.baseline.position:
                same_position += 1
            if same_position == _MATCH_COUNT:
                break
        verified = [sample for sample in matches if sample.status != "unavailable"]
        return {"goal": goal, "matches": matches, "required": _MATCH_COUNT, "same_position": same_position,
                "verified": len(verified), "met": sum(sample.status == "met" for sample in verified),
                "unknown_times": unknown_times, "note": note}


def forget_training_goal(settings, memory, user: str) -> None:
    with connect(settings.lockfile) as client:
        memory.forget_goal(goal_key(user, client.account()))
    memory.forget_goal(training_note_key(user))


def training_progress_evidence(settings, memory, user: str) -> dict:
    try:
        progress = training_progress(settings, memory, user)
    except ClientError:
        return {"error": "无法读取训练进度，请确认已登录国服客户端大厅。", "code": "training_unavailable"}

    goal = progress["goal"]
    if goal is None:
        note = progress.get("note")
        text = "当前国服账号尚未设置训练目标。可在网页的训练区设置补刀差、对位经济差或死亡数目标。"
        if note:
            text += f"\nAI 训练备注：{note}"
        return {**progress, "text": text}

    metric = goal.metric
    label, unit = METRIC_LABELS[metric], METRIC_UNITS[metric]
    if metric == "deaths":
        headline = f"训练目标是整局死亡不超过 {goal.threshold} 次，核对基准局后同区同位置的 {progress['required']} 场比赛。"
    else:
        headline = (f"训练目标是 10 分钟{label}较对位最多落后 {goal.threshold} {unit}，"
                    f"核对基准局后同区同位置的 {progress['required']} 场比赛。")
    lines = [headline]
    sources = {}

    def describe(sample: CsSample) -> str:
        if metric == "deaths":
            return f"整局死亡 {sample.player_value} 次"
        if sample.delta is None:
            return sample.reason or "暂无法核对"
        return (f"10 分钟{label} {sample.player_value} 对 {sample.opponent_value}，"
                f"差值 {sample.delta:+d}")

    def add_sample(sample: CsSample, prefix: str) -> None:
        line = f"{prefix} {sample.game_id}，{describe(sample)}。"
        if sample.source:
            sources[sample.source] = line
        lines.append(f"{line} [{sample.source}]" if sample.source else line)

    add_sample(goal.baseline, "基准局")
    if notice := progress.get("notice"):
        lines.append(notice)
    else:
        lines.append(f"已确认 {progress['same_position']} 场同位置对局，核对了 {progress['verified']} 场，其中 {progress['met']} 场达标。")
        if progress["unknown_times"]:
            lines.append(f"还有 {progress['unknown_times']} 场战绩缺少开局时间，无法确认顺序。")
        labels = {"met": "达标", "missed": "未达标", "unavailable": "待核对"}
        for sample in progress["matches"]:
            add_sample(sample, labels[sample.status])
    return {**progress, "goal": goal.model_dump(), "matches": [sample.model_dump() for sample in progress["matches"]],
            "sources": sources, "text": "\n".join(lines)}


# 兼容旧调用名。
set_cs_goal = set_training_goal
cs_progress = training_progress
forget_cs_goal = forget_training_goal
