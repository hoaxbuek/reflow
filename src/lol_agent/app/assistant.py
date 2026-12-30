from pathlib import Path
from threading import Event, Thread

from lol_agent.features.review.service import Service, SessionConflict
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError
from lol_agent.data_sources.cn.timeline import load_review_match, load_timeline, sync_recent
from lol_agent.domain.review import Review
from pydantic import ValidationError


def watch(settings, user, lockfile, stop, notify=print):
    previous = None
    while not stop.is_set():
        try:
            count = sync_recent(settings, user, lockfile)
            if count or previous != "ready":
                notify(f"逐分钟时间线同步就绪，新增 {count} 场。")
            previous = "ready"
        except ClientError as exc:
            if str(exc) != previous:
                notify(f"等待客户端：{exc}")
            previous = str(exc)
        stop.wait(30)


def timeline_lines(metadata, frames):
    player_id = metadata["player_id"]
    for frame in frames:
        entries = frame.get("participantFrames") or {}
        if isinstance(entries, list):
            entries = {str(p["participantId"]): p for p in entries if "participantId" in p}
        stats = entries.get(str(player_id)) or {}
        sec = frame["timestamp"] // 1000
        events = [e for e in frame.get("events") or [] if isinstance(e, dict)]
        event_types = ", ".join(dict.fromkeys(e.get("type", "?") for e in events))
        yield (f"{sec//60:02}:{sec%60:02}  累计金币 {stats.get('totalGold', '—')}  "
               f"可用 {stats.get('currentGold', '—')}  等级 {stats.get('level', '—')}  "
               f"经验 {stats.get('xp', '—')}  线上/野区补刀 "
               f"{stats.get('minionsKilled', '—')}/{stats.get('jungleMinionsKilled', '—')}  "
               f"本帧事件 {len(events)} {event_types}".rstrip())


def assistant(settings: Settings, user: str, session: str, lockfile: Path | None):
    service = Service(settings)
    stop = Event()
    sync = Thread(target=watch, args=(settings, user, lockfile, stop), daemon=True)
    sync.start()
    print("助手已启动。输入 /时间线 查看最近一局每分钟的数据，也可询问某一分钟。输入 /退出 关闭。")
    try:
        while True:
            question = input("> ").strip()
            if question in {"/退出", "/quit"}:
                break
            if not question:
                continue
            try:
                request = Review(question=question)
                if not request.asks_swings and (
                    question == "/时间线"
                    or any(word in question for word in ("每分钟", "每一分钟", "逐分钟", "整局时间线"))
                ):
                    print("\n".join(timeline_lines(*load_timeline(settings, user, lockfile))))
                    continue
                result = service.run(user, session, Review(question=question),
                                     default_match=lambda: load_review_match(settings, user, lockfile))
                print(result["answer"])
                for citation in result["citations"]:
                    if citation.get("source"):
                        print(f"[{citation['id']}] {citation['source']}")
                print(f"回溯编号 {result['trace_id']}")
            except (ClientError, SessionConflict, ValidationError) as exc:
                print(exc)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        stop.set()
        sync.join(timeout=2)
        service.close()
