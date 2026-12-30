"""从 Data Dragon 拉取全英雄属性，生成 champion_meta.json（对位层的事实来源）。

字段：numeric key、中文名、英文 id、title、职业标签、攻击距离、资源类型。
可重复运行；失败时保留旧文件。
"""
import io
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "lol_agent" / "rag" / "champion_meta.json"
VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "reflow-ingest/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def build() -> dict:
    latest = json.loads(fetch(VERSIONS_URL).decode("utf-8"))[0]
    data = json.loads(fetch(f"https://ddragon.leagueoflegends.com/cdn/{latest}/data/zh_CN/champion.json").decode("utf-8"))
    champions = {}
    for entry in data["data"].values():
        stats = entry.get("stats") or {}
        champions[str(entry["key"])] = {
            "name": entry["name"],
            "en": entry["id"],
            "title": entry.get("title", ""),
            "tags": list(entry.get("tags", [])),
            "attackrange": int(stats.get("attackrange", 0)),
            "partype": entry.get("partype", ""),
        }
    payload = {"patch": latest, "source": "https://ddragon.leagueoflegends.com", "champions": champions}
    io.open(OUT, "w", encoding="utf-8", newline="\n").write(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return payload


def main():
    payload = build()
    print(f"patch {payload['patch']}: {len(payload['champions'])} champions -> {OUT.name}")


if __name__ == "__main__":
    main()
