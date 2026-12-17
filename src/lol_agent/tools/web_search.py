import html
import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from lol_agent.core.config import SearchSettings
from lol_agent.core.tool import Tool
from lol_agent.data_sources.web_search import configured_backends


class WebSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=400, description="发送给搜索服务的查询")
    backend: Literal["auto", "merge", "brave", "tavily"] = "auto"
    freshness: Literal["day", "week", "month", "year"] | None = None
    limit: int = Field(default=5, ge=1, le=10)


def clean_text(value, limit: int) -> str:
    return re.sub(r"<[^>]*>", "", html.unescape(value)).strip()[:limit] if isinstance(value, str) else ""


def canonical_url(url: str) -> str | None:
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
        return None
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"gclid", "fbclid"}]
    authority = parts.netloc.lower()
    if (parts.scheme, port) in {("http", 80), ("https", 443)}:
        authority = authority.rsplit(":", 1)[0]
    return urlunsplit((parts.scheme, authority, parts.path or "/", urlencode(sorted(query)), ""))


def search_backend(client, backend, query, limit, freshness):
    try:
        raw = backend.search(client, backend.key, query, limit, freshness)
        if not isinstance(raw, list):
            raise ValueError("Invalid search results")
        results = []
        for item in raw[:limit]:
            if not isinstance(item, dict) or not (url := canonical_url(item.get("url"))):
                continue
            results.append({"url": url, "title": clean_text(item.get("title"), 180) or url,
                            "text": clean_text(item.get("description") or item.get("content"), 500)})
        return results, None
    except httpx.TimeoutException:
        return [], "timeout"
    except httpx.HTTPStatusError as exc:
        return [], f"http_{exc.response.status_code}"
    except httpx.RequestError:
        return [], "connection_error"
    except ValueError:
        return [], "invalid_response"


def merge_results(batches: dict[str, list], limit: int) -> list[dict]:
    hits, scores = {}, {}
    for backend, batch in batches.items():
        seen = set()
        for rank, result in enumerate(batch, start=1):
            url = result["url"]
            if url in seen:
                continue
            seen.add(url)
            if url not in hits:
                citation = "web-" + sha256(url.encode()).hexdigest()[:12]
                hits[url] = {"id": citation, **result, "providers": []}
                scores[url] = 0.0
            hits[url]["providers"].append(backend)
            if len(result["text"]) > len(hits[url]["text"]):
                hits[url]["text"] = result["text"]
            scores[url] += 1 / (60 + rank)
    return [hits[url] for url in sorted(scores, key=lambda url: -scores[url])[:limit]]


class WebSearchTool(Tool):
    name: str = "search_web"
    description: str = "检索网页摘要和链接。可自动选择来源、指定来源，或合并 Brave 与 Tavily。"
    args_schema: type[BaseModel] = WebSearchInput
    settings: SearchSettings = Field(default_factory=SearchSettings, exclude=True, repr=False)

    def _run(self, query: str, backend="auto", freshness=None, limit=5) -> dict:
        sources = configured_backends(self.settings)
        order = ("brave", "tavily") if freshness else ("tavily", "brave")
        names = [name for name in order if name in sources] if backend in {"auto", "merge"} else [backend]
        if not names or any(name not in sources for name in names):
            return {"code": "search_unconfigured", "error": "所选搜索服务尚未配置。", "results": []}
        batches, errors = {}, {}
        with httpx.Client(timeout=self.settings.timeout, follow_redirects=False) as client:
            def fetch(name):
                return search_backend(client, sources[name], query, limit, freshness)

            if backend == "merge" and len(names) > 1:
                with ThreadPoolExecutor(max_workers=len(names)) as pool:
                    outcomes = dict(zip(names, pool.map(fetch, names), strict=True))
            else:
                outcomes = {}
                for name in names:
                    outcomes[name] = fetch(name)
                    if outcomes[name][0]:
                        break
        for name, (results, error) in outcomes.items():
            if error:
                errors[name] = error
            else:
                batches[name] = results
        merged = merge_results(batches, limit)
        response = {"results": merged, "attempted": list(outcomes), "backend_errors": errors}
        if not merged:
            response.update(code="no_results" if batches else "search_unavailable",
                            error="没有匹配的网页。" if batches else "搜索服务暂时不可用。")
        return response
