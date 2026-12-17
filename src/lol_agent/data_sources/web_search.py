from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from lol_agent.core.config import SearchSettings


def brave_search(client: httpx.Client, key: str, query: str, limit: int, freshness: str | None) -> list:
    params = {"q": query, "count": limit}
    if freshness:
        params["freshness"] = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}[freshness]
    response = client.get("https://api.search.brave.com/res/v1/web/search",
                          params=params, headers={"X-Subscription-Token": key})
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get("web", {}), dict):
        raise ValueError("Invalid search response")
    return data.get("web", {}).get("results", [])


def tavily_search(client: httpx.Client, key: str, query: str, limit: int, freshness: str | None) -> list:
    payload = {"query": query, "max_results": limit, "search_depth": "basic", "include_answer": False}
    if freshness:
        payload["time_range"] = freshness
    response = client.post("https://api.tavily.com/search", json=payload,
                           headers={"Authorization": f"Bearer {key}"})
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid search response")
    return data.get("results", [])


@dataclass(frozen=True)
class SearchBackend:
    name: str
    key: str = field(repr=False)
    search: Callable[[httpx.Client, str, str, int, str | None], list]


def configured_backends(settings: SearchSettings) -> dict[str, SearchBackend]:
    return {backend.name: backend for backend in (
        SearchBackend("brave", settings.brave_key, brave_search),
        SearchBackend("tavily", settings.tavily_key, tavily_search),
    ) if backend.key}
