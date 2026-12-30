"""通过 SGP（Service Gateway Proxy）查询官方 teamPosition，补齐 LCU 战绩投影裁掉的位置字段。"""
from __future__ import annotations

from urllib.parse import quote

import httpx

POSITIONS = frozenset({"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"})

# 腾讯区 SGP 地址白名单（与 LeagueAkari builtin.ts 一致）；不在表内的平台宁可不查也不拼域名，防 token 外发。
SGP_BASE_URLS = {
    "BGP2": "https://bgp2-k8s-sgp.lol.qq.com:21019",
    "HN1": "https://hn1-k8s-sgp.lol.qq.com:21019",
    "HN10": "https://hn10-k8s-sgp.lol.qq.com:21019",
    "TJ100": "https://tj100-sgp.lol.qq.com:21019",
    "TJ101": "https://tj101-sgp.lol.qq.com:21019",
    "NJ100": "https://nj100-sgp.lol.qq.com:21019",
    "GZ100": "https://gz100-sgp.lol.qq.com:21019",
    "CQ100": "https://cq100-sgp.lol.qq.com:21019",
    "PBE": "https://pbe-sgp.lol.qq.com:21019",
    "PREPBE": "https://prepbe-sgp.lol.qq.com:21019",
}


_ALLOWED_HOSTS = frozenset(httpx.URL(base).host for base in SGP_BASE_URLS.values())


def _http_get(url: str, token: str) -> tuple[int, dict | None]:
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or parsed.host not in _ALLOWED_HOSTS:
        raise ValueError("非白名单 SGP 主机")
    # 独立于本机 LCU 的 http 客户端：默认公网 CA 校验，且绝不携带 LCU 的 Basic 认证密码。
    with httpx.Client(trust_env=False, follow_redirects=False,
                      timeout=httpx.Timeout(10.0, connect=6.0)) as http:
        response = http.get(url, headers={"Authorization": f"Bearer {token}",
                                          "Accept": "application/json"})
    if response.status_code != 200:
        return response.status_code, None
    try:
        data = response.json()
    except ValueError:
        return response.status_code, None
    return response.status_code, data if isinstance(data, dict) else None


def _access_token(client) -> str | None:
    data = client.get("/entitlements/v1/token")
    token = data.get("accessToken") if isinstance(data, dict) else None
    return token if isinstance(token, str) and token else None


def fetch_match_summary(client, game_id) -> dict | None:
    """拉取 SGP SUMMARY（内含官方 teamPosition）；失败返回 None 让 LCU 流程正常降级。"""
    try:
        gid = str(game_id)
        if not gid.isdigit():
            return None
        token = _access_token(client)
        auth = client.get("/lol-rso-auth/v1/authorization")
        platform = auth.get("currentPlatformId") if isinstance(auth, dict) else None
        base = SGP_BASE_URLS.get(platform) if isinstance(platform, str) else None
        if not token or not base:
            return None
        path = f"/match-history-query/v1/products/lol/{platform}_{int(gid)}/SUMMARY"
        url = base + quote(path, safe="/")
        status, data = _http_get(url, token)
        if status == 401:
            refreshed = _access_token(client)
            if not refreshed:
                return None
            status, data = _http_get(url, refreshed)
        if status != 200 or not isinstance(data, dict):
            return None
        game = data.get("json") if isinstance(data.get("json"), dict) else data
        if str(game.get("gameId")) != gid or not isinstance(game.get("participants"), list):
            return None
        return game
    except Exception:
        return None


def merge_official_positions(participants, summary) -> tuple[list[dict], int]:
    """把 SGP 的官方 teamPosition/individualPosition 按 participantId 合入名册副本。"""
    merged_list = [dict(p) for p in participants if isinstance(p, dict)]
    if not summary or not isinstance(summary.get("participants"), list):
        return merged_list, 0
    by_pid = {sp["participantId"]: sp for sp in summary["participants"]
              if isinstance(sp, dict) and isinstance(sp.get("participantId"), int)}
    count = 0
    for entry in merged_list:
        sp = by_pid.get(entry.get("participantId"))
        if not sp:
            continue
        own_puuid, sp_puuid = entry.get("puuid"), sp.get("puuid")
        if own_puuid and sp_puuid and own_puuid != sp_puuid:
            continue
        for key in ("teamPosition", "individualPosition"):
            value = sp.get(key)
            if value in POSITIONS:
                entry[key] = value
        if any(entry.get(k) in POSITIONS for k in ("teamPosition", "individualPosition")):
            count += 1
    return merged_list, count


def merge_official_loadout(participants, summary) -> list[dict]:
    """补齐名册的召唤师技能 ID 与符文 ID（用于基础冷却参考与星界洞悉识别，不代表剩余冷却）。"""
    merged_list = [dict(p) for p in participants if isinstance(p, dict)]
    if not summary or not isinstance(summary.get("participants"), list):
        return merged_list
    by_pid = {sp["participantId"]: sp for sp in summary["participants"]
              if isinstance(sp, dict) and isinstance(sp.get("participantId"), int)}
    for entry in merged_list:
        sp = by_pid.get(entry.get("participantId"))
        if not sp:
            continue
        own_puuid, sp_puuid = entry.get("puuid"), sp.get("puuid")
        if own_puuid and sp_puuid and own_puuid != sp_puuid:
            continue
        for key in ("spell1Id", "spell2Id"):
            if type(entry.get(key)) is not int and type(sp.get(key)) is int:
                entry[key] = sp[key]
        if not entry.get("perk_ids"):
            perks = sp.get("perks") if isinstance(sp.get("perks"), dict) else {}
            ids = []
            for style in perks.get("styles") or []:
                if not isinstance(style, dict):
                    continue
                for sel in style.get("selections") or []:
                    if isinstance(sel, dict) and type(sel.get("perk")) is int:
                        ids.append(sel["perk"])
            if ids:
                entry["perk_ids"] = ids[:10]
        if not entry.get("augment_ids"):
            augs = [sp.get(f"playerAugment{i}") for i in range(1, 7)]
            entry["augment_ids"] = [a for a in augs if type(a) is int and a > 0][:6]
    return merged_list
