"""拉取 101 官方海克斯大乱斗（KIWI / 海斗）快照写入 stats.sqlite3 海克斯表（不改 knowledge.json、不写大 JSON）。

特性：
- 入参与字段列名严格按 101 前端主包官方解析器（bs/rr/Dt）核对。
- 网络请求在线程池执行（每线程独立 httpx.Client），SQLite 写入集中在主线程单连接逐任务事务提交。
- 每个分片数据与 hex_progress 进度在同一事务落盘，支持中断后直接重跑断点续拉。

用法：python -m evals.fetch_101_hex_snapshot --versions 16.24 --workers 6
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx

from lol_agent.rag.stats_store import (
    ensure_schema,
    load_hex_done_ids,
    replace_hex_partition,
    save_hex_meta,
    stats_db_path,
)

API_BASE = "https://mlol.qt.qq.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://101.qq.com/"}
AUG_DICT_URL = "https://game.gtimg.cn/images/lol/act/img/js/kiwi/kiwi_augments.json"
SOURCE_URL = "https://101.qq.com/#/rankings/hextech"
ROOT = Path(__file__).resolve().parents[1]

# 官方列名数组（与 strategy 主包内 nv/rv/av/iv/fv/dv/Ci/Ks 逐项一致）
COL_AUG_RANK = ["rank", "id", "rarity", "reliable", "winrate", "lift", "pickrate", "sample", "coverage"]
COL_HERO_RANK = ["rank", "id", "tier", "winrate", "wins", "pickrate", "recommend"]
COL_HERO_AUG = ["rank", "id", "rarity", "gainType", "sample", "winrate", "lift", "reliable", "upper", "tier"]
COL_IV = ["id", "rank", "reliable", "lift", "winrate", "baseWinrate", "pickrate", "sample", "fit"]
COL_TIMING = ["stage", "recommend", "winrate", "reliable", "tier", "sample", "pickrate", "sampleTag"]
COL_SYN = ["rank", "id", "sample", "winrate", "expected", "lift"]
COL_CI = ["id", "rank", "winrate", "lift", "pickrate", "sample"]
COL_REL = ["id", "rank", "winrate", "lift", "sample"]

_thread_local = threading.local()


def _client() -> httpx.Client:
    c = getattr(_thread_local, "client", None)
    if c is None:
        c = httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(15.0, connect=6.0))
        _thread_local.client = c
    return c


def api_get_raw(path: str, params: dict) -> dict:
    """GET 并按前端 bs() 解包内层 JSON 对象（data.result 或 _fieldValues 第一个值）。"""
    last_err = None
    for attempt in range(4):
        try:
            r = _client().get(API_BASE + path, params=params, headers=HEADERS)
            if r.status_code != 200:
                last_err = RuntimeError(f"HTTP {r.status_code}")
                time.sleep(0.5 * (attempt + 1))
                continue
            env = r.json()
            if env.get("code") != 0 or (env.get("result") not in (None, 0)):
                last_err = RuntimeError(f"code={env.get('code')} msg={str(env.get('message') or env.get('msg'))[:60]}")
                time.sleep(0.5 * (attempt + 1))
                continue
            data = env.get("data")
            raw = None
            if isinstance(data, dict):
                raw = data.get("result")
                if not raw and isinstance(data.get("_fieldValues"), dict) and data["_fieldValues"]:
                    raw = next(iter(data["_fieldValues"].values()))
            if raw is None and isinstance(env.get("result"), dict):
                raw = env["result"]
            # code=0 且内层为空字符串代表该分片合法无数据，返回空对象记进度，不做无谓重试。
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                return {}
            if isinstance(raw, str):
                parsed = json.loads(raw)
            else:
                parsed = raw
            if isinstance(parsed, dict):
                return parsed
            last_err = RuntimeError("内层不是 JSON 对象")
        except Exception as exc:
            last_err = exc
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"101 海克斯接口失败 {path} {params}: {last_err}")


def rr(s, cols, cols_alt=None) -> list[dict]:
    """严格按官方 rr()：按 # 分行、_ 分列，列数与主/备列名数组匹配才收。"""
    if not isinstance(s, str) or not s.strip():
        return []
    out = []
    for row in s.split("#"):
        if not row.strip():
            continue
        parts = row.split("_")
        use = cols if len(parts) == len(cols) else (cols_alt if cols_alt and len(parts) == len(cols_alt) else None)
        if not use:
            continue
        out.append({k: (parts[i] if i < len(parts) else "") for i, k in enumerate(use)})
    return out


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _i(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _clean_int_id(v) -> int | None:
    s = str(v or "").strip()
    if not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None  # 过滤 id='0' 占位行


# task_kind -> (是否需要逐分片 item_id，SQL 写库映射)
def build_tasks(version: str, champion_ids: list[int], augment_ids: list[int],
                kinds: set[str] | None = None) -> list[tuple[str, str]]:
    all_kinds = ("augment_rank", "hero_rank", "hero_augment", "timing", "synergy", "aug_heroes",
                 "hero_build", "hero_spell", "hero_relation")
    use = set(kinds) if kinds else set(all_kinds)
    tasks: list[tuple[str, str]] = []
    if "augment_rank" in use:
        tasks.append(("augment_rank", "all"))
    if "hero_rank" in use:
        tasks.append(("hero_rank", "all"))
    if "hero_augment" in use:
        tasks.extend(("hero_augment", str(c)) for c in champion_ids)
    if "timing" in use:
        tasks.extend(("timing", str(a)) for a in augment_ids)
    if "synergy" in use:
        tasks.extend(("synergy", str(a)) for a in augment_ids)
    if "aug_heroes" in use:
        tasks.extend(("aug_heroes", str(a)) for a in augment_ids)
    if "hero_build" in use:
        tasks.extend(("hero_build", str(c)) for c in champion_ids)
    if "hero_spell" in use:
        tasks.extend(("hero_spell", str(c)) for c in champion_ids)
    if "hero_relation" in use:
        tasks.extend(("hero_relation", str(c)) for c in champion_ids)
    return tasks


def execute_network_task(version: str, task_kind: str, item_id: str) -> dict:
    """纯网络拉取与解析（不碰数据库连接，可安全放线程池执行）。"""
    if task_kind == "augment_rank":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_augment_rank",
                            {"version_id": version, "rarity": "0", "sort_metric": "1", "sort_order": "2"})
        rows = rr(inner.get("datadetails") or inner.get("data_details"), COL_AUG_RANK)
        return {"kind": task_kind, "item_id": item_id, "rows": rows, "dtstatdate": str(inner.get("dtstatdate") or "")}
    if task_kind == "hero_rank":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_hero_rank",
                            {"version_id": version, "sort_metric": "1", "sort_order": "2"})
        rows = rr(inner.get("datadetails") or inner.get("data_details"), COL_HERO_RANK)
        return {"kind": task_kind, "item_id": item_id, "rows": rows}
    if task_kind == "hero_augment":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_hero_augment_performance", {
            "version_id": version, "championid": item_id, "city_id": "255", "stage": "255",
            "rarity": "255", "gain_filter": "255", "sort_metric": "1", "sort_order": "2",
        })
        rows = rr(inner.get("data_details") or inner.get("datadetails"), COL_HERO_AUG)
        return {"kind": task_kind, "item_id": item_id, "rows": rows}
    if task_kind == "timing":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_augment_pick_timing",
                            {"version_id": version, "augmentid": item_id})
        return {"kind": task_kind, "item_id": item_id,
                "rows": rr(inner.get("datadetails") or inner.get("data_details"), COL_TIMING)}
    if task_kind == "synergy":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_augments_relative", {
            "version_id": version, "augmentid": item_id, "championid": "all",
            "relation_type": "255", "sort_metric": "1", "sort_order": "2",
        })
        return {"kind": task_kind, "item_id": item_id,
                "rows": rr(inner.get("data_details") or inner.get("datadetails"), COL_SYN)}
    if task_kind == "aug_heroes":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_augment_hero_perf", {
            "version_id": version, "augmentid": item_id, "gain_filter": "0",
            "sort_metric": "1", "sort_order": "2",
        })
        return {"kind": task_kind, "item_id": item_id,
                "rows": rr(inner.get("datadetails") or inner.get("data_details"), COL_IV)}
    if task_kind == "hero_build":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_hero_shoes_core",
                            {"version_id": version, "championid": item_id})
        return {"kind": task_kind, "item_id": item_id,
                "payload": {"shoes": rr(inner.get("shoes_details"), COL_CI),
                            "triples": rr(inner.get("triple_details"), COL_CI)}}
    if task_kind == "hero_spell":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_hero_summoner_skill",
                            {"version_id": version, "championid": item_id})
        return {"kind": task_kind, "item_id": item_id,
                "payload": rr(inner.get("datadetails") or inner.get("data_details"), COL_CI)}
    if task_kind == "hero_relation":
        inner = api_get_raw("/go/battle_info/odp_proxy/hex_station_hero_relation",
                            {"version_id": version, "championid": item_id})
        return {"kind": task_kind, "item_id": item_id,
                "payload": {"ally": rr(inner.get("ally_details"), COL_REL),
                            "counter": rr(inner.get("counter_details"), COL_REL),
                            "countered": rr(inner.get("countered_details"), COL_REL)}}
    raise ValueError(f"未知任务类型 {task_kind}")


def persist_task_result(conn: sqlite3.Connection, version: str, res: dict) -> None:
    """在主线程单连接内将解析结果与进度标记在同一事务提交。"""
    kind, item_id = res["kind"], res["item_id"]
    if kind == "augment_rank":
        rows = []
        for r in res["rows"]:
            aid = _clean_int_id(r.get("id"))
            if aid is not None:
                rows.append((version, aid, _f(r["winrate"]), _f(r["lift"]), _i(r["sample"]),
                             json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_augment_rank WHERE version=?", (version,),
                              "INSERT OR REPLACE INTO hex_augment_rank VALUES(?,?,?,?,?,?)", rows)
    elif kind == "hero_rank":
        rows = []
        for r in res["rows"]:
            cid = _clean_int_id(r.get("id"))
            if cid is not None:
                rows.append((version, cid, _f(r["winrate"]), json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_hero_rank WHERE version=?", (version,),
                              "INSERT OR REPLACE INTO hex_hero_rank VALUES(?,?,?,?)", rows)
    elif kind == "hero_augment":
        cid = int(item_id)
        rows = []
        for r in res["rows"]:
            aid = _clean_int_id(r.get("id"))
            if aid is not None:
                rows.append((version, cid, aid, _f(r["winrate"]), _f(r["lift"]), _i(r["sample"]),
                             json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_hero_augment WHERE version=? AND champion_id=?", (version, cid),
                              "INSERT OR REPLACE INTO hex_hero_augment VALUES(?,?,?,?,?,?,?)", rows)
    elif kind == "timing":
        aid = int(item_id)
        rows = []
        for r in res["rows"]:
            rows.append((version, aid, _i(r["stage"]), json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_augment_timing WHERE version=? AND augment_id=?", (version, aid),
                              "INSERT OR REPLACE INTO hex_augment_timing VALUES(?,?,?,?)", rows)
    elif kind == "synergy":
        aid = int(item_id)
        rows = []
        for r in res["rows"]:
            pid = _clean_int_id(r.get("id"))
            if pid is not None:
                rows.append((version, aid, pid, _f(r["lift"]), _i(r["sample"]), json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_augment_synergy WHERE version=? AND augment_id=?", (version, aid),
                              "INSERT OR REPLACE INTO hex_augment_synergy VALUES(?,?,?,?,?,?)", rows)
    elif kind == "aug_heroes":
        aid = int(item_id)
        rows = []
        for r in res["rows"]:
            cid = _clean_int_id(r.get("id"))
            if cid is not None:
                rows.append((version, aid, cid, _f(r["winrate"]), _f(r["lift"]), _i(r["sample"]),
                             json.dumps(r, ensure_ascii=False)))
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_augment_heroes WHERE version=? AND augment_id=?", (version, aid),
                              "INSERT OR REPLACE INTO hex_augment_heroes VALUES(?,?,?,?,?,?,?)", rows)
    elif kind == "hero_build":
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_hero_detail WHERE version=? AND champion_id=? AND kind='build'",
                              (version, int(item_id)),
                              "INSERT OR REPLACE INTO hex_hero_detail VALUES(?,?,?,?)",
                              [(version, int(item_id), "build", json.dumps(res["payload"], ensure_ascii=False))])
    elif kind == "hero_spell":
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_hero_detail WHERE version=? AND champion_id=? AND kind='spell'",
                              (version, int(item_id)),
                              "INSERT OR REPLACE INTO hex_hero_detail VALUES(?,?,?,?)",
                              [(version, int(item_id), "spell", json.dumps(res["payload"], ensure_ascii=False))])
    elif kind == "hero_relation":
        replace_hex_partition(conn, version, kind, item_id,
                              "DELETE FROM hex_hero_detail WHERE version=? AND champion_id=? AND kind='relation'",
                              (version, int(item_id)),
                              "INSERT OR REPLACE INTO hex_hero_detail VALUES(?,?,?,?)",
                              [(version, int(item_id), "relation", json.dumps(res["payload"], ensure_ascii=False))])
    else:
        raise ValueError(f"无法落库的 kind：{kind}")


def load_static_dictionaries() -> tuple[dict, dict, dict]:
    """从腾讯官方 CDN 强化字典、本机 LCU 装备表和本地静态技能表组装字典（装备离线兜底 game_aliases）。"""
    r = _client().get(AUG_DICT_URL, headers=HEADERS)
    r.raise_for_status()
    aug_raw = r.json()
    augments = {}
    for a in aug_raw:
        if not isinstance(a, dict) or not a.get("augmentID"):
            continue
        aid = str(a["augmentID"])
        # 只收适用于 KIWI 的强化（246 个均含 KIWI）
        if "KIWI" not in str(a.get("mode", "KIWI")):
            continue
        augments[aid] = {
            "name_cn": a.get("name_cn") or a.get("name_en") or aid,
            "name_en": a.get("name_en") or "",
            "level": a.get("level") or "",
            "tooltip": a.get("tooltip") or "",
        }

    from lol_agent.data_sources.cn.lcu import connect
    items: dict[str, str] = {}
    try:
        with connect(None) as client:
            raw_items = client.get_json("/lol-game-data/assets/v1/items.json")
        for it in raw_items:
            if isinstance(it, dict) and type(it.get("id")) is int and it.get("name"):
                items[str(it["id"])] = str(it["name"])
    except Exception:
        pass
    if not items:
        # 离线兜底：从已有游戏总表 item 条目取
        ga = json.loads((ROOT / "src/lol_agent/rag/game_aliases.json").read_text("utf-8"))
        for e in ga.get("entries", []):
            if e.get("type") == "item":
                items[str(e["id"])] = e["name"]

    sm_path = ROOT / "src/lol_agent/rag/summoner_spells.json"
    spells = {}
    if sm_path.exists():
        sm = json.loads(sm_path.read_text("utf-8"))
        spells = {sid: s["name"] for sid, s in (sm.get("spells") or {}).items() if isinstance(s, dict)}
    return augments, items, spells


def run_fetch(db_path: Path | None = None, versions: tuple[str, ...] = ("16.24",), workers: int = 6,
              kinds: set[str] | None = None, fetch_fn=execute_network_task,
              dict_loader=load_static_dictionaries) -> dict:
    db_path = Path(db_path) if db_path is not None else stats_db_path()
    ensure_schema(db_path)
    t0 = time.perf_counter()
    augments, items, spells = dict_loader()
    champion_ids = sorted(int(k) for k in json.loads(
        (ROOT / "src/lol_agent/rag/champion_names.json").read_text("utf-8"))["champions"].keys())
    augment_ids = sorted(int(k) for k in augments.keys() if str(k).isdigit() and int(k) > 0)

    total_done, total_failed = 0, 0
    summary = {}
    with closing(sqlite3.connect(str(db_path), timeout=60)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=60000")
        for version in versions:
            # meta 字典每次都确保存在（覆盖同版本 meta 无副作用）
            if load_hex_done_ids(conn, version, "meta") != {"all"}:
                save_hex_meta(conn, version, {
                    "version_id": version, "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "source_url": SOURCE_URL, "augments": augments, "items": items, "spells": spells,
                    "tier_label": "101 海克斯大乱斗默认统计口径",
                })
            # augment_rank 先同步落库，确保后续强化详情任务只针对本版榜内真实存在的强化 ID。
            use_augment_rank = kinds is None or "augment_rank" in kinds
            if use_augment_rank and "all" not in load_hex_done_ids(conn, version, "augment_rank"):
                res0 = fetch_fn(version, "augment_rank", "all")
                persist_task_result(conn, version, res0)
            ranked_ids_row = [r[0] for r in conn.execute(
                "SELECT augment_id FROM hex_augment_rank WHERE version=?", (version,))]
            use_aug_ids = sorted(ranked_ids_row) if ranked_ids_row else augment_ids

            tasks = build_tasks(version, champion_ids, use_aug_ids, kinds=kinds)
            done_map = {kind: load_hex_done_ids(conn, version, kind) for kind, _ in tasks}
            pending = [(k, i) for k, i in tasks if i not in done_map[k]]
            print(f"[{version}] 总任务 {len(tasks)}，已完成跳过 {len(tasks) - len(pending)}，"
                  f"本次待拉 {len(pending)}", flush=True)

            v_done, v_fail, dtstats = 0, 0, []
            if pending:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = {ex.submit(fetch_fn, version, k, i): (k, i) for k, i in pending}
                    for fut in as_completed(futs):
                        k, i = futs[fut]
                        try:
                            res = fut.result()
                            persist_task_result(conn, version, res)
                            v_done += 1
                            if res.get("dtstatdate"):
                                dtstats.append(res["dtstatdate"])
                        except Exception as exc:
                            v_fail += 1
                            print(f"  [WARN] 失败 {version} {k} {i}: {type(exc).__name__} {str(exc)[:120]}", flush=True)
                        done_so_far = len(tasks) - len(pending) + v_done + v_fail
                        if (v_done + v_fail) % 100 == 0 or (v_done + v_fail) == len(pending):
                            elapsed = time.perf_counter() - t0
                            rate = (v_done + v_fail) / max(0.1, elapsed)
                            print(f"  [{version}] 进度 {v_done + v_fail}/{len(pending)}"
                                  f"（累计完成 {done_so_far}/{len(tasks)}），成功 {v_done} 失败 {v_fail}，"
                                  f"速率 {rate:.1f} req/s，耗时 {elapsed:.0f}s", flush=True)
            if dtstats:
                meta = conn.execute("SELECT meta_json FROM hex_meta WHERE version=?", (version,)).fetchone()
                if meta:
                    m = json.loads(meta[0])
                    m["dtstatdate"] = max(dtstats)
                    with conn:
                        conn.execute("UPDATE hex_meta SET meta_json=? WHERE version=?",
                                     (json.dumps(m, ensure_ascii=False), version))
            total_done += v_done
            total_failed += v_fail
            summary[version] = {"done_now": v_done, "failed_now": v_fail, "total_tasks": len(tasks)}
            elapsed_total = time.perf_counter() - t0
            print(f"[{version}] 完成：本次成功 {v_done}、失败 {v_fail}，累计耗时 {elapsed_total:.1f}s", flush=True)
    return {"done": total_done, "failed": total_failed,
            "elapsed_s": round(time.perf_counter() - t0, 1), "versions": summary}


def main() -> int:
    parser = argparse.ArgumentParser(description="拉取 101 海克斯大乱斗快照到 stats.sqlite3")
    parser.add_argument("--versions", nargs="+", default=["16.24", "16.23"])
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--kinds", nargs="*", default=None)
    args = parser.parse_args()
    summary = run_fetch(args.db, tuple(args.versions), args.workers, set(args.kinds) if args.kinds else None)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
