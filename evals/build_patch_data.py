"""把 OP.GG 抓取数据（三个 CSV）压缩成 patch 版本化运行时数据层。

输出写入 src/lol_agent/rag/stats.sqlite3（opgg_* 表）：
- matchups: {"{champ_key}|{role}|{opp_key}": {win_rate, games, label, reliability}}
- builds:   {"{champ_key}|{role}": {tier, win_rate, pick_rate, ban_rate, runes, build, boots,
                                    skills, advantage_top5, disadvantage_top5, source_url}}
- roles:    {champ_key: [roles]}  —— 权威分路（供位置池与查询对齐）

对位与出装资料在运行时由 registry 合成为证据文本（patch 版本化，O(1) 查询），
不进入 knowledge.json 检索池。可重复运行。
"""
import csv
import io
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def patch_line(version: str | None) -> str | None:
    match = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)*", (version or "").strip())
    return match[1] if match else None


ROLE_TO_POS = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MID": "MIDDLE", "ADC": "BOTTOM", "SUPPORT": "UTILITY",
    "MIDDLE": "MIDDLE", "BOTTOM": "BOTTOM", "UTILITY": "UTILITY",
}


def build(roster_csv: Path, role_matchups_csv: Path, matchups_long_csv: Path) -> dict:
    with io.open(role_matchups_csv, encoding="utf-8-sig", newline="") as f:
        role_rows = list(csv.DictReader(f))

    builds = {}
    roles: dict[str, list[str]] = {}
    patch = None
    fetched_at = None
    for row in role_rows:
        patch = row["patch_official"]
        fetched_at = row.get("fetched_at_utc")
        champ = normalize(row["champion_en"])
        role = ROLE_TO_POS.get(row["role"], row["role"])
        roles.setdefault(champ, []).append(role)
        builds[f"{champ}|{role}"] = {
            "tier": row.get("opgg_tier_label") or "",
            "win_rate": row.get("overall_win_rate_pct") or "",
            "pick_rate": row.get("overall_pick_rate_pct") or "",
            "ban_rate": row.get("overall_ban_rate_pct") or "",
            "runes": row.get("runes_recommended_cn") or "",
            "build": row.get("core_build_items_cn") or "",
            "boots": row.get("boots_cn") or "",
            "skills": row.get("skill_max_order") or "",
            "advantage_top5": row.get("advantage_matchups_top5") or "",
            "disadvantage_top5": row.get("disadvantage_matchups_top5") or "",
            "source_url": row.get("build_source_url") or "",
        }

    matchups = {}
    with io.open(matchups_long_csv, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            champ = normalize(row["champion_en"])
            opp = normalize(row["opponent_en"])
            role = ROLE_TO_POS.get(row["role"], row["role"])
            matchups[f"{champ}|{role}|{opp}"] = {
                "win_rate": row.get("win_rate_pct") or "",
                "games": row.get("games") or "",
                "label": row.get("matchup_result") or "",
                "reliability": row.get("sample_reliability") or "",
            }

    payload = {
        "patch": patch,
        "patch_line": patch_line(patch),
        "region": role_rows[0].get("region") if role_rows else "",
        "tier_filter": role_rows[0].get("tier_filter") if role_rows else "",
        "queue": role_rows[0].get("queue") if role_rows else "",
        "fetched_at": fetched_at,
        "roles": roles,
        "matchups": matchups,
        "builds": builds,
    }
    return payload


def main():
    sys_path_added = str(ROOT / "src")
    import sys
    if sys_path_added not in sys.path:
        sys.path.insert(0, sys_path_added)
    import sqlite3
    from contextlib import closing
    from lol_agent.rag.stats_store import ensure_schema, import_opgg_payload, stats_db_path

    rosters = sorted(ROOT.glob("lol_patch*_champion_roster.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    role_files = sorted(ROOT.glob("lol_patch*_champion_role_matchups.csv"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    long_files = sorted(ROOT.glob("lol_patch*_matchups_long.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not (rosters and role_files and long_files):
        raise FileNotFoundError("未找到 OP.GG 抓取 CSV")
    db_path = stats_db_path()
    payload = build(rosters[0], role_files[0], long_files[0])
    ensure_schema(db_path)
    with closing(sqlite3.connect(str(db_path), timeout=60)) as db:
        n = import_opgg_payload(db, payload)
    print(f"patch {payload['patch']}: builds={len(payload['builds'])}, matchups={n}, "
          f"roles={len(payload['roles'])} -> SQLite {db_path}")


if __name__ == "__main__":
    main()
