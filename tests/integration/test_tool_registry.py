import json

import httpx
import pytest

from lol_agent.features.review.service import Service
from lol_agent.core.config import SearchSettings, Settings
from lol_agent.core.tool import ToolArgumentsError, ToolRegistry
from lol_agent.domain.review import Review
from lol_agent.tools.calculator import CalculatorTool
from lol_agent.tools.web_search import WebSearchTool


def test_registered_calculator_validates_and_runs():
    tool = CalculatorTool()
    registry = ToolRegistry(tool)
    assert registry.describe()[0]["parameters"]["required"] == ["expression"]
    assert registry.invoke("calculate", {"expression": "(1287 - 410) / 5"})["result"] == "175.4"
    assert registry.invoke("calculate", {"expression": "0.1 + 0.2"})["result"] == "0.3"
    for expression in ("1/0", "sqrt(2)", "2**1000"):
        assert registry.invoke("calculate", {"expression": expression})["code"] == "invalid_expression"
    with pytest.raises(ToolArgumentsError):
        registry.invoke("calculate", {"expression": "1+2", "extra": 1})
    with pytest.raises(ValueError, match="已注册"):
        registry.register(tool)


@pytest.fixture
def search_http(monkeypatch):
    calls = []
    responses = {}
    client_factory = httpx.Client

    def handle(request):
        calls.append(request)
        response = responses[request.url.host]
        if isinstance(response, Exception):
            raise response
        return response

    def client(**kwargs):
        return client_factory(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr("lol_agent.tools.web_search.httpx.Client", client)
    return calls, responses


def test_search_merges_duplicate_urls_and_keeps_sources(search_http):
    calls, responses = search_http
    responses.update({
        "api.search.brave.com": httpx.Response(200, json={"web": {"results": [
            {"title": "共享", "url": "https://example.com/shared?utm_source=brave", "description": "内容"},
        ]}}),
        "api.tavily.com": httpx.Response(200, json={"results": [
            {"title": "共享标题", "url": "https://example.com/shared#part", "content": "更完整的内容"},
            {"title": "单独报道", "url": "https://example.org/other", "content": "另一来源"},
        ]}),
    })
    tool = WebSearchTool(settings=SearchSettings(brave_key="brave-fake", tavily_key="tavily-fake"))
    result = ToolRegistry(tool).invoke("search_web", {"query": "补丁更新", "backend": "merge", "freshness": "week"})
    assert [hit["url"] for hit in result["results"]] == ["https://example.com/shared", "https://example.org/other"]
    assert result["results"][0]["providers"] == ["brave", "tavily"]
    brave = next(request for request in calls if request.url.host.startswith("api.search."))
    tavily = next(request for request in calls if request.url.host == "api.tavily.com")
    assert brave.url.params["freshness"] == "pw" and brave.headers["X-Subscription-Token"] == "brave-fake"
    assert (
        json.loads(tavily.content)["time_range"] == "week" and tavily.headers["Authorization"] == "Bearer tavily-fake"
    )


def test_agent_search_falls_back_and_does_not_load_a_match(tmp_path, search_http):
    calls, responses = search_http
    responses.update({
        "api.tavily.com": httpx.ReadTimeout("hidden vendor detail"),
        "api.search.brave.com": httpx.Response(200, json={"web": {"results": [
            {"title": "官方公告", "url": "https://example.com/patch", "description": "<b>更新</b>内容"},
        ]}}),
    })
    settings = Settings(tmp_path, environment={"TAVILY_API_KEY": "tavily-fake", "BRAVE_SEARCH_API_KEY": "brave-fake"})
    service = Service(settings)

    def unexpected():
        pytest.fail("Utility requests should not load a League Client match")

    result = service.run("p", "search", Review(question="联网搜索：补丁更新"), default_match=unexpected)
    assert [request.url.host for request in calls] == ["api.tavily.com", "api.search.brave.com"]
    assert json.loads(calls[0].content)["query"] == "补丁更新"
    assert result["evidence"][0]["backend_errors"] == {"tavily": "timeout"}
    assert "https://example.com/patch" in result["answer"] and "部分搜索服务" in result["answer"]
    assert "hidden vendor detail" not in result["answer"]
    calc = service.run("p", "calculator", Review(question="计算：0.1 + 0.2"), default_match=unexpected)
    assert calc["answer"] == "0.1 + 0.2 = 0.3 [calculator]"


def test_search_reports_unconfigured_and_total_outage(search_http):
    calls, responses = search_http
    args = {"query": "补丁更新", "backend": "merge"}
    assert ToolRegistry(WebSearchTool()).invoke("search_web", args)["code"] == "search_unconfigured"
    assert not calls
    responses.update({"api.tavily.com": httpx.Response(429), "api.search.brave.com": httpx.Response(503)})
    configured = WebSearchTool(settings=SearchSettings(brave_key="brave-fake", tavily_key="tavily-fake"))
    result = ToolRegistry(configured).invoke("search_web", args)
    assert result["code"] == "search_unavailable" and result["results"] == []
    assert result["backend_errors"] == {"tavily": "http_429", "brave": "http_503"}
