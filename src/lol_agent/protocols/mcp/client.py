from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from datetime import timedelta
from types import MappingProxyType

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client import streamable_http as http_transport
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, Tool as MCPToolDefinition


class MCPDiscoveryError(RuntimeError):
    pass


class MCPClient:
    """An initialized connection with a catalog scoped to the caller's allowlist."""

    def __init__(self, session: ClientSession, tools: Mapping[str, MCPToolDefinition]):
        self._session = session
        self.tools = MappingProxyType(dict(tools))

    @classmethod
    @asynccontextmanager
    async def stdio(cls, params: StdioServerParameters, *, allowed_tools: Collection[str], timeout: float = 10,
                    max_catalog_pages: int = 8) -> AsyncIterator["MCPClient"]:
        async with stdio_client(params) as (reader, writer):
            async with cls._connect(reader, writer, allowed_tools, timeout, max_catalog_pages) as client:
                yield client

    @classmethod
    @asynccontextmanager
    async def streamable_http(cls, url: str, *, allowed_tools: Collection[str], headers: dict[str, str] | None = None,
                              timeout: float = 10, max_catalog_pages: int = 8) -> AsyncIterator["MCPClient"]:
        async with _http_streams(url, headers, timeout) as (reader, writer, _):
            async with cls._connect(reader, writer, allowed_tools, timeout, max_catalog_pages) as client:
                yield client

    @classmethod
    @asynccontextmanager
    async def _connect(cls, reader, writer, allowed_tools, timeout, max_catalog_pages):
        if timeout <= 0 or max_catalog_pages < 1:
            raise ValueError("MCP 超时和目录页数上限必须为正数")
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=timeout)) as session:
            await session.initialize()
            tools = await _discover(session, set(allowed_tools), max_catalog_pages)
            yield cls(session, tools)

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        if name not in self.tools:
            raise KeyError(f"工具不在此 MCP 连接的允许目录中：{name}")
        return await self._session.call_tool(name, arguments)


async def _discover(session: ClientSession, allowed: set[str], max_pages: int) -> dict[str, MCPToolDefinition]:
    tools = {}
    cursor = None
    seen = set()
    for _ in range(max_pages):
        if allowed.issubset(tools):
            return tools
        page = await session.list_tools() if cursor is None else await session.list_tools(cursor)
        tools.update((tool.name, tool) for tool in page.tools if tool.name in allowed)
        cursor = page.nextCursor
        if allowed.issubset(tools) or cursor is None:
            return tools
        if cursor in seen:
            raise MCPDiscoveryError("MCP 服务返回了重复的工具目录游标")
        seen.add(cursor)
    raise MCPDiscoveryError("MCP 工具目录超过配置的发现页数")


@asynccontextmanager
async def _http_streams(url: str, headers: dict[str, str] | None, timeout: float):
    modern = getattr(http_transport, "streamable_http_client", None)
    if modern is None:
        async with http_transport.streamablehttp_client(url, headers=headers, timeout=timeout,
                                                        sse_read_timeout=timeout) as streams:
            yield streams
        return
    async with httpx.AsyncClient(headers=headers, timeout=timeout) as http:
        async with modern(url, http_client=http) as streams:
            yield streams
