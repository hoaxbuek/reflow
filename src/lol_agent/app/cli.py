import argparse
import json
import logging
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import get_args

from lol_agent.features.review.service import Service, SessionConflict
from lol_agent.app.assistant import assistant, timeline_lines, watch
from lol_agent.data_sources.cn.timeline import load_review_match, load_timeline
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.local import load_match
from lol_agent.data_sources.cn.lcu import ClientError, connect
from lol_agent.domain.review import Decision, IntervalAction, Review, ReviewAction, UtilityAction
from lol_agent.features.training.service import (
    current_goal_summary, forget_training_goal, training_note_key, training_progress_evidence,
)
from lol_agent.llm.provider import embedding_provider
from lol_agent.memory.backend import build_memory
from lol_agent.memory.player_profile import PlayerProfile
from lol_agent.memory.import_sqlite import import_sqlite_memory
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.rag.vector_cache import cache_embeddings
from lol_agent.security.identity import user_key
from lol_agent.tools.registry import review_tools


def main():
    parser = argparse.ArgumentParser(description="英雄联盟国服赛后复盘")
    parser.add_argument("--user", default="local")
    parser.add_argument("--session", default="review")
    sub = parser.add_subparsers(dest="command")
    watcher = sub.add_parser("watch", help="持续同步国服近期战绩，Ctrl+C 结束")
    watcher.add_argument("--lockfile", type=Path)
    timeline = sub.add_parser("timeline", help="查看整局逐分钟快照和事件")
    timeline.add_argument("--game-id", type=int)
    timeline.add_argument("--lockfile", type=Path)
    timeline.add_argument("--json", action="store_true", help="输出全体玩家的原始时间线帧")
    review = sub.add_parser("review")
    review.add_argument("question")
    source = review.add_mutually_exclusive_group()
    source.add_argument("--match", type=Path)
    source.add_argument("--same-match", action="store_true")
    source.add_argument("--game-id", type=int, help="从本机国服客户端读取对局")
    review.add_argument("--opponent-id", type=int)
    review.add_argument("--lockfile", type=Path)
    review.add_argument("--minute", type=int)
    review.add_argument("--focus", choices=["auto", "lane", "notes", "both"], default="auto")
    review.add_argument("--goal")
    review.add_argument("--review-plan", action="store_true")
    resume = sub.add_parser("resume")
    resume.add_argument("decision", choices=["approve", "reject"])
    resume.add_argument("--approval-id", required=True, help="填写暂停响应中的待审批编号")
    resume.add_argument("--plan", nargs="+", choices=(
        *get_args(ReviewAction), *get_args(IntervalAction), *get_args(UtilityAction), "get_training_progress",
    ))
    tools = sub.add_parser("tools", help="列出或直接运行已注册工具")
    tool_commands = tools.add_subparsers(dest="tool_command", required=True)
    tool_commands.add_parser("list", help="列出工具、说明和 JSON 参数 schema")
    run_tool = tool_commands.add_parser("run")
    run_tool.add_argument("name")
    run_tool.add_argument("arguments", help="工具的 JSON 参数对象")
    run_tool.add_argument("--match", type=Path, help="对局工具所需的本地样本")
    run_tool.add_argument("--opponent-id", type=int, help="本地原始时间线中的对位参赛者编号")
    run_tool.add_argument("--lockfile", type=Path, help="训练进度工具使用的国服客户端 lockfile")
    sub.add_parser("goal")
    sub.add_parser("forget-goal")
    profile = sub.add_parser("profile", help="查看或编辑跨会话玩家记忆")
    profile_commands = profile.add_subparsers(dest="profile_command", required=True)
    profile_commands.add_parser("show")
    save_profile = profile_commands.add_parser("save")
    save_profile.add_argument("data", help="完整的玩家记忆 JSON")
    profile_commands.add_parser("clear")
    sub.add_parser("forget-session")
    sub.add_parser("prune")
    trace = sub.add_parser("trace", help="查看指定用户和会话的复盘轨迹")
    trace.add_argument("--limit", type=int, default=20, choices=range(1, 51), metavar="1-50")
    trace.add_argument("--before", type=int, help="上页的 next_before")
    trace.add_argument("--trace-id", help="只查询一次复盘及其审批操作")
    migrate = sub.add_parser("migrate-memory", help="导入旧 SQLite 记忆到 MySQL 和 Redis")
    migrate.add_argument("--from-dir", type=Path, help="旧数据库目录，默认使用 LOL_DATA_DIR")
    history = sub.add_parser("history", help="查询国服大厅当前账号的近期战绩")
    history.add_argument("--limit", type=int, choices=range(1, 21), default=5)
    history.add_argument("--lockfile", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings.load()
    if args.command == "profile":
        owner = user_key(args.user)
        if args.profile_command == "save":
            try:
                profile_data = PlayerProfile.model_validate_json(args.data)
            except ValueError as exc:
                parser.exit(1, f"{exc}\n")
        with closing(build_memory(settings)) as memory:
            profiles = memory.profiles
            if args.profile_command == "clear":
                profiles.forget(owner)
            record = profiles.put(owner, profile_data) if args.profile_command == "save" else profiles.get(owner)
        print(record.model_dump_json(indent=2))
        return
    if args.command == "migrate-memory":
        try:
            imported = import_sqlite_memory(settings, args.from_dir or settings.data_dir)
        except ValueError as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(imported))
        return
    if args.command == "tools":
        try:
            running = args.tool_command == "run"
            match = load_match(args.match, args.opponent_id) if running and args.match else None
            search_settings = settings.search if running and args.name == "search_web" else None
            progress = None
            if running and args.name == "get_training_progress":
                if args.lockfile:
                    settings = replace(settings, lockfile=args.lockfile)

                def progress():
                    with closing(build_memory(settings)) as memory:
                        return training_progress_evidence(settings, memory, args.user)

            embeddings = None
            if running and args.name == "search_notes":
                embeddings = cache_embeddings(embedding_provider(settings), settings)
            registry = review_tools(match, load_review_notes(settings.data_dir), embeddings, search_settings,
                                    training_progress=progress, vector_min_score=settings.rag_vector_min_score)
            if args.tool_command == "list":
                result = registry.describe()
            else:
                if args.name not in registry:
                    parser.error("工具未注册")
                result = registry.invoke(args.name, json.loads(args.arguments))
        except (ValueError, OSError):
            parser.error("无法读取或校验工具参数")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if isinstance(result, dict) and "error" in result:
            parser.exit(1)
        return
    if args.command == "timeline":
        try:
            meta, frames = load_timeline(settings, args.user, args.lockfile, args.game_id)
        except ClientError as exc:
            parser.exit(1, f"{exc}\n")
        if args.json:
            print(json.dumps({**meta, "frames": frames}, ensure_ascii=False))
        else:
            print("\n".join(timeline_lines(meta, frames)))
        return
    if args.command is None:
        return assistant(settings, args.user, args.session, None)
    if args.command == "watch":
        try:
            watch(settings, args.user, args.lockfile, Event())
        except KeyboardInterrupt:
            pass
        return
    match = None
    if args.command == "history":
        try:
            with connect(args.lockfile) as client:
                print(json.dumps(client.history(args.limit), ensure_ascii=False, indent=2))
                return
        except ClientError as exc:
            parser.exit(1, f"{exc}\n")
    if args.command == "review" and (args.match or args.game_id is not None):
        try:
            match = (load_match(args.match, args.opponent_id) if args.match else
                     load_review_match(settings, args.user, args.lockfile, args.opponent_id, args.game_id))
        except (OSError, ValueError) as exc:
            parser.exit(1, f"{exc}\n")
    if args.command == "review" and args.lockfile:
        settings = replace(settings, lockfile=args.lockfile)
    with closing(Service(settings)) as svc:
        if args.command == "trace":
            try:
                result = svc.session_trace(args.user, args.session, limit=args.limit, before=args.before, trace_id=args.trace_id)
            except ValueError as exc:
                parser.exit(1, f"{exc}\n")
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "review":
            plans = {"auto": None, "lane": ["lane_gold"], "notes": ["search_notes"], "both": ["lane_gold", "search_notes"]}
            request = Review(question=args.question, match=match, reuse_match=args.same_match,
                             **({"minute": args.minute} if args.minute is not None else {}),
                             plan=plans[args.focus], review_plan=args.review_plan,
                             training_goal=args.goal)
        elif args.command == "resume":
            request = Decision(approve=args.decision == "approve", plan=args.plan, approval_id=args.approval_id)
        elif args.command == "goal":
            print(current_goal_summary(svc.settings, svc.memory, args.user) or "尚无训练目标")
            return
        elif args.command == "forget-goal":
            try:
                forget_training_goal(svc.settings, svc.memory, args.user)
            except ClientError:
                svc.memory.forget_goal(training_note_key(args.user))
                parser.exit(1, "无法读取当前游戏账号，已清除 AI 备注；结构化目标未改动。\n")
            return
        elif args.command == "prune":
            svc.memory.prune(svc.settings.retention_days)
            return
        else:
            svc.forget_session(args.user, args.session)
            return
        default_match = None
        if args.command == "review" and args.focus != "notes":
            default_match = lambda: load_review_match(settings, args.user, args.lockfile, args.opponent_id)
        try:
            result = svc.run(args.user, args.session, request, default_match=default_match)
        except SessionConflict as exc:
            parser.exit(1, f"{exc} (trace_id={exc.trace_id})\n")
        except ClientError as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
