"""离线拉取 101 数据站（国服）峡谷数据快照并写入 SQLite 库（stats.sqlite3）。

用法：python -m evals.fetch_101_snapshot --versions 16.23 16.24
只写独立 stats.sqlite3 中的 lol101_* 表，不修改 knowledge.json，不再生成单个大 JSON。
解析口径来自 101 前端 strategy 包内已核对的解析函数。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
API_BASE = "https://mlol.qt.qq.com"
from lol_agent.rag.stats_store import ensure_schema, import_lol101_snapshot, stats_db_path
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://101.qq.com/"}

# 101 API 的分路代码 -> 项目 Position 代码（SUPPORT -> UTILITY）
API_LANE_TO_POS = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MID": "MIDDLE", "MIDDLE": "MIDDLE",
    "BOTTOM": "BOTTOM", "SUPPORT": "UTILITY", "UTILITY": "UTILITY",
}
POS_TO_API_LANE = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MIDDLE": "MIDDLE",
    "BOTTOM": "BOTTOM", "UTILITY": "SUPPORT",
}
LANES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
SKILL_CODE = {1: "Q", 2: "W", 3: "E", 4: "R"}
DURATION_LABELS = {
    1: "<20分钟", 2: "20-25分钟", 3: "25-30分钟", 4: "30-35分钟", 5: "35-40分钟", 6: "40分钟以上",
}
CAMP_NAMES = {
    "BLUEGOLEM": "蓝buff(苍蓝雕文魔像)", "REDLIZARD": "红buff(绯红印记树怪)",
    "GROMP": "魔沼蛙(蛤蟆)", "WOLF": "暗影狼(三狼)", "RAPTOR": "锋喙鸟(F6)", "KRUG": "石甲虫",
    "SCUTTLE": "河蟹(峡谷迅捷蟹)", "DRAGON": "小龙", "BARON": "大龙(纳什男爵)", "HERALD": "先锋",
}

_thread_local = threading.local()


def _client() -> httpx.Client:
    c = getattr(_thread_local, "client", None)
    if c is None:
        c = httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(15.0, connect=6.0))
        _thread_local.client = c
    return c


def api_get(path: str, params: dict):
    """GET mlol.qt.qq.com 并解包 {code:0, data:{_fieldValues:{...:str}}} 为内部 JSON 对象；带 3 次重试。"""
    url = API_BASE + path
    last_err = None
    for attempt in range(3):
        try:
            r = _client().get(url, params=params, headers=HEADERS)
            if r.status_code != 200:
                last_err = RuntimeError(f"HTTP {r.status_code}")
                time.sleep(0.4 * (attempt + 1))
                continue
            env = r.json()
            if env.get("code") != 0 or (env.get("result") not in (None, 0)):
                raise ValueError(f"101 接口返回非零 code={env.get('code')}")
            data = env.get("data")
            if isinstance(data, list):
                return data
            raw = None
            if isinstance(data, dict):
                fv = data.get("_fieldValues")
                if isinstance(fv, dict) and fv:
                    raw = next(iter(fv.values()))
                elif isinstance(data.get("result"), (str, dict)):
                    raw = data["result"]
            if raw is None and isinstance(env.get("result"), (dict, list)):
                raw = env["result"]
            if raw is None and isinstance(data, dict) and not fv_or(data):
                raw = data
            if isinstance(raw, str):
                parsed = json.loads(raw)
            else:
                parsed = raw
            if isinstance(parsed, (dict, list)):
                return parsed
            return {}
        except Exception as exc:
            last_err = exc
            time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"101 接口拉取失败 {path} {params}: {last_err}")


def fv_or(data: dict) -> bool:
    fv = data.get("_fieldValues")
    return isinstance(fv, dict) and bool(fv)


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def parse_rank_list(inner: dict, limit: int = 20) -> list[dict]:
    out = []
    for row in (inner.get("datadetails") or "").split("#"):
        a = row.split("_")
        if len(a) < 7 or not a[1].isdigit():
            continue
        out.append({
            "rank": _i(a[0]), "hero_id": _i(a[1]), "tier": a[2], "lane_code": a[3],
            "win_rate": _f(a[4]), "pick_rate": _f(a[5]), "ban_rate": _f(a[6]),
        })
        if len(out) >= limit:
            break
    return out


def parse_newlane(inner: dict) -> dict[str, dict]:
    out = {}
    raw = inner.get("lane_details") or inner.get("data_details") or ""
    for row in str(raw).split("#"):
        if not row or row == "-1":
            continue
        if "：" in row:
            label, body = row.split("：", 1)
        elif ":" in row:
            label, body = row.split(":", 1)
        else:
            continue
        pos = API_LANE_TO_POS.get(label.strip().upper())
        d = body.split("_")
        if not pos or len(d) < 6:
            continue
        out[pos] = {
            "pick_rate": _f(d[0]), "win_rate": _f(d[1]), "ban_rate": _f(d[2]),
            "tier": d[3], "rank": _i(d[4]), "lane_ratio": _f(d[5]),
        }
    return out


def parse_matchups(inner: dict) -> list[dict]:
    detail = inner.get("data_details")
    if isinstance(detail, str):
        detail = json.loads(detail) if detail.strip().startswith("{") else {}
    if not isinstance(detail, dict):
        return []
    cards = []
    for side, key in (("bad", "bad"), ("good", "good")):
        rows = detail.get(key) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            opp = _i(row.get("op_championid"))
            total = _i(row.get("total_games"))
            if opp <= 0 or total <= 0:
                continue
            laning = []
            for chunk in str(row.get("laning") or "").split("#"):
                if "_" in chunk:
                    st, tx = chunk.split("_", 1)
                    if tx.strip():
                        laning.append({"stage": st.strip(), "text": tx.strip()})
            tips = {}
            for chunk in str(row.get("skill_responses") or "").split("#"):
                if "_" in chunk:
                    sk, tx = chunk.split("_", 1)
                    if sk.strip() in ("Q", "W", "E", "R") and tx.strip():
                        tips[sk.strip()] = tx.strip()
            cards.append({
                "side": side,
                "rank": _i(row.get("rn"), len(cards) + 1),
                "opponent_id": opp,
                "total_games": total,
                "win_games": _i(row.get("win_games")),
                "win_rate": _f(row.get("winrate")),
                "summary": str(row.get("summary") or "").strip(),
                "items": [s.strip() for s in str(row.get("counter_items") or "").split("#") if s.strip()],
                "runes": [s.strip() for s in str(row.get("key_runes") or "").split("#") if s.strip()],
                "spells": str(row.get("summoner_spells") or "").strip(),
                "laning": laning,
                "skill_tips": tips,
                "teamfight": str(row.get("teamfight_plan") or "").strip(),
            })
    return cards


def parse_build(inner: dict) -> dict:
    def rows(key, n):
        raw = inner.get(key) or ""
        out = []
        if not raw or raw == "-1":
            return out
        for chunk in str(raw).split("#"):
            l = chunk.split("_")
            if len(l) < 4 or not l[0]:
                continue
            ids = [_i(x) for x in l[0].split(",") if _i(x) > 0]
            if ids:
                out.append({"equip_ids": ids, "pick_rate": _f(l[2]), "win_rate": _f(l[3])})
            if len(out) >= n:
                break
        return out

    return {
        "stat_date": str(inner.get("dtstatdate") or ""),
        "starting": rows("starting_details", 3),
        "shoes": rows("shoes_details", 3),
        "core": rows("core_details", 3),
        "forth": rows("forth_details", 2),
    }


def parse_runes(inner: dict) -> list[dict]:
    raw = inner.get("rune_top_details") or ""
    out = []
    for chunk in str(raw).split("#")[:3]:
        f = chunk.split("_")
        if len(f) < 7:
            continue
        ids = [_i(x) for x in f[3].split(",") if _i(x) > 0]
        if len(ids) < 6:
            continue
        out.append({
            "rank": _i(f[0]), "keyperk_id": _i(f[1]), "style_code": f[2],
            "primary_ids": ids[:4], "sub_ids": ids[4:6], "stat_ids": ids[6:9],
            "pick_rate": _f(f[4]), "win_rate": _f(f[5]), "games": _i(f[6]),
        })
    return out


def parse_skills(inner: dict) -> list[dict]:
    rows = []
    for chunk in str(inner.get("data_details") or "").split("#"):
        a = chunk.split("_")
        if len(a) < 4:
            continue
        s1, s2 = _i(a[0]), _i(a[1])
        if s1 <= 0 or s2 <= 0:
            continue
        rows.append({"spell_ids": [s1, s2], "win_rate": _f(a[2]), "pick_rate": _f(a[3])})
    rows.sort(key=lambda r: -r["pick_rate"])
    return rows[:3]


def parse_skill_points(inner: dict) -> list[dict]:
    sections = str(inner.get("detaildetails") or "").split("$")
    out = []
    for sec in sections[:2]:
        parts = sec.split("@")
        if len(parts) < 2:
            continue
        head = parts[0].split(":")
        variants = []
        for v in parts[1:3]:
            k = v.split("_")
            if not k[0]:
                continue
            order = [SKILL_CODE[_i(x)] for x in k[0].split(",") if _i(x) in SKILL_CODE]
            variants.append({"level_order": order, "pick_rate": _f(k[1]), "win_rate": _f(k[2])})
        out.append({"main_skills_rate": _f(head[1]) if len(head) > 1 else 0.0, "variants": variants})
    return out


def parse_jungle(inner: dict) -> list[dict]:
    raw = str(inner.get("data_details") or "")
    out = []
    for m in re.finditer(r"([^$:\[\]]+)\s*[:：]\s*\[([^\]]*)\]", raw):
        header = m.group(1).strip()
        side_m = re.search(r"(?:[*_])(100|200)$", header)
        if side_m:
            side = "blue" if side_m.group(1) == "100" else "red"
        elif header.endswith("100"):
            side = "blue"
        elif header.endswith("200"):
            side = "red"
        else:
            side = "all"
        rows = []
        for chunk in m.group(2).split("#"):
            t = chunk.strip().split("_")
            if len(t) < 5:
                continue
            camps = [c.strip().upper() for c in t[1].split(",") if c.strip()]
            if camps:
                rows.append({"rank": _i(t[0]), "camps": camps, "games": _i(t[2]),
                             "pick_rate": _f(t[3]), "win_rate": _f(t[4])})
        rows.sort(key=lambda r: (r["rank"], -r["games"]))
        for r in rows[:3]:
            out.append({"side": side, **r})
    return out[:6]


def parse_duration(inner: dict) -> list[dict]:
    out = []
    for chunk in str(inner.get("data_details") or "").split("#"):
        a = chunk.split("_")
        if len(a) < 3:
            continue
        code = _i(a[0])
        out.append({"range": DURATION_LABELS.get(code, str(code)), "win_rate": _f(a[1]), "rank": _i(a[2])})
    return out


def fetch_version(version_id: str, roster: dict, item_dict: dict, perk_dict: dict, spell_dict: dict,
                  workers: int = 6) -> dict:
    t0 = time.time()
    vlist = api_get("/go/database/versionlist", {"zone": "lol", "from": "h5"}).get("data") or []
    pub_date = next((v.get("public_date", "") for v in vlist if v.get("name") == version_id), "")

    rankings = {}
    for pos in LANES:
        inner = api_get("/go/battle_info/odp_proxy/lol_101strategy", {
            "itier": 255, "version_id": version_id, "lane": POS_TO_API_LANE[pos],
            "sort_metric": 1, "sort_order": 2,
        })
        rankings[pos] = parse_rank_list(inner, limit=20)

    champion_ids = sorted(int(k) for k in roster)
    heroes = {}
    lane_combo_count = 0
    card_count = 0
    done = 0
    lock = threading.Lock()

    failed = 0

    def work_cid(cid: int):
        try:
            nl_inner = api_get("/go/battle_info/odp_proxy/lol_101strategy_newlane", {
                "itier": 255, "version_id": version_id, "championid": cid,
            })
            lane_stats = parse_newlane(nl_inner)
        except Exception:
            lane_stats = {}
        lanes_out = {}
        # 5 个位置并发查询是否有 ai_opponent 样本卡
        with ThreadPoolExecutor(max_workers=5) as inner_ex:
            fut_map = {
                inner_ex.submit(api_get, "/go/battle_info/odp_proxy/lol_101strategy_ai_opponent",
                                {"itier": 255, "version_id": version_id,
                                 "lane": POS_TO_API_LANE[pos], "championid": cid}): pos
                for pos in LANES
            }
            ai_results = {}
            for fut in as_completed(fut_map):
                pos = fut_map[fut]
                try:
                    ai_results[pos] = parse_matchups(fut.result())
                except Exception:
                    ai_results[pos] = []

        for pos in LANES:
            cards = ai_results.get(pos) or []
            if not cards:
                continue
            base_p = {"itier": 255, "version_id": version_id, "championid": cid}
            lane_data = {"matchups": cards}
            if pos in lane_stats:
                lane_data["lane_stat"] = lane_stats[pos]
            lane_data["build"] = parse_build(api_get("/go/battle_info/odp_proxy/lol_101strategy_build",
                                                     {**base_p, "lane": POS_TO_API_LANE[pos]}))
            lane_data["runes"] = parse_runes(api_get("/go/battle_info/odp_proxy/lol_101strategy_runeinfo",
                                                    {**base_p, "lane": POS_TO_API_LANE[pos]}))
            lane_data["skills"] = parse_skills(api_get("/go/battle_info/odp_proxy/lol_101strategy_skill",
                                                      {**base_p, "lane": POS_TO_API_LANE[pos]}))
            lane_data["skill_points"] = parse_skill_points(api_get(
                "/go/battle_info/odp_proxy/lol_101strategy_skill_point", {**base_p, "lane": POS_TO_API_LANE[pos]}))
            lane_data["duration"] = parse_duration(api_get(
                "/go/battle_info/odp_proxy/lol_101strategy_duration", {**base_p, "lane": POS_TO_API_LANE[pos]}))
            if pos == "JUNGLE":
                lane_data["jungle"] = parse_jungle(api_get(
                    "/go/battle_info/odp_proxy/lol_101strategy_jungle", base_p))
            lanes_out[pos] = lane_data
        return cid, lane_stats, lanes_out

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(work_cid, cid): cid for cid in champion_ids}
        for fut in as_completed(futures):
            try:
                cid, lane_stats, lanes_out = fut.result()
            except Exception:
                with lock:
                    failed += 1
                    done += 1
                continue
            with lock:
                done += 1
                if lanes_out:
                    heroes[str(cid)] = {"lanes": lanes_out, "lane_stats": lane_stats}
                    lane_combo_count += len(lanes_out)
                    card_count += sum(len(v["matchups"]) for v in lanes_out.values())
                if done % 15 == 0 or done == len(champion_ids):
                    print(f"[{version_id}] 进度 {done}/{len(champion_ids)} 英雄；已入库分路组合 {lane_combo_count}，"
                          f"对位攻略卡 {card_count}；耗时 {time.time()-t0:.1f}s", flush=True)

    # 字典只保留快照里实际用到的 ID，保证自包含又不冗余。
    used_items, used_perks, used_spells = set(), set(), set()
    for h in heroes.values():
        for ln in h["lanes"].values():
            for b in ln.get("build", {}).values():
                if isinstance(b, list):
                    for row in b:
                        used_items.update(row["equip_ids"])
            for r in ln.get("runes", []):
                used_perks.update(r["primary_ids"] + r["sub_ids"] + r["stat_ids"] + [r["keyperk_id"]])
            for s in ln.get("skills", []):
                used_spells.update(s["spell_ids"])
    missing_items = [x for x in sorted(used_items) if str(x) not in item_dict]
    missing_perks = [x for x in sorted(used_perks) if str(x) not in perk_dict]
    missing_spells = [x for x in sorted(used_spells) if str(x) not in spell_dict]
    if missing_items or missing_perks or missing_spells:
        raise ValueError(f"快照字典缺失 ID：items={missing_items[:10]} "
                         f"perks={missing_perks[:10]} spells={missing_spells[:10]}")

    return {
        "source": "101数据站（国服）",
        "source_url": "https://101.qq.com/#/rankings/rift",
        "api_base": API_BASE,
        "version_id": version_id,
        "version_public_date": pub_date,
        "itier": 255,
        "tier_label": "全段位综合",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "dictionaries": {
            "items": {str(k): item_dict[str(k)] for k in sorted(used_items)},
            "perks": {str(k): perk_dict[str(k)] for k in sorted(used_perks)},
            "spells": {str(k): spell_dict[str(k)] for k in sorted(used_spells)},
            "camps": CAMP_NAMES,
            "heroes": {str(cid): f"{m['name']} {m.get('hero_name', '')}".strip()
                       for cid_str, m in roster.items() for cid in [int(cid_str)]},
        },
        "rankings": rankings,
        "heroes": heroes,
    }


def build_dictionaries() -> tuple[dict, dict, dict]:
    sys.path.insert(0, str(ROOT / "src"))
    from lol_agent.data_sources.cn.lcu import connect

    with connect() as client:
        items = client.http.get("/lol-game-data/assets/v1/items.json").json()
        perks = client.http.get("/lol-game-data/assets/v1/perks.json").json()
        spells = client.http.get("/lol-game-data/assets/v1/summoner-spells.json").json()
    item_dict = {}
    for it in sorted(items, key=lambda x: (not bool(x.get("inStore")), x.get("id", 0))):
        if isinstance(it.get("id"), int) and 1000 <= it["id"] < 10000 and it.get("name"):
            item_dict.setdefault(str(it["id"]), it["name"])
    perk_dict = {str(p["id"]): p["name"] for p in perks if isinstance(p, dict) and p.get("id") and p.get("name")}
    spell_dict = {}
    for s in sorted(spells, key=lambda x: x.get("id", 99999)):
        if isinstance(s.get("id"), int) and 1 <= s["id"] < 100 and s.get("name"):
            spell_dict.setdefault(str(s["id"]), s["name"])
    return item_dict, perk_dict, spell_dict


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--versions", nargs="+", default=["16.23", "16.24"])
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    roster = json.loads((ROOT / "src" / "lol_agent" / "rag" / "champion_names.json").read_text("utf-8"))["champions"]
    item_dict, perk_dict, spell_dict = build_dictionaries()
    for ver in args.versions:
        print(f"开始拉取 101 版本 {ver} ...", flush=True)
        snap = fetch_version(ver, roster, item_dict, perk_dict, spell_dict, workers=args.workers)
        db_path = stats_db_path()
        ensure_schema(db_path)
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(str(db_path), timeout=60)) as db:
            lanes_n, cards_n = import_lol101_snapshot(db, snap)
        print(f"完成 {ver}：已写入 SQLite {db_path}（lanes={lanes_n}, cards={cards_n}，库大小 "
              f"{db_path.stat().st_size / 1024 / 1024:.2f} MB）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
