import asyncio
import json
import socket
import sys
from pathlib import Path

import pytest
import uvicorn

mcp = pytest.importorskip("mcp")
from mcp.client.stdio import stdio_client
from mcp import ClientSession, StdioServerParameters

from lol_agent.core.config import Settings
from lol_agent.protocols.mcp.client import MCPClient
from lol_agent.protocols.mcp.server import server
from lol_agent.tools.protocol_tools import mcp_tool


def test_stdio_tool_roundtrip():
    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "lol_agent.app.mcp"],
                                       env={"LOL_EMBEDDING_MODEL": ""})
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            result = await session.list_tools()
            assert {t.name for t in result.tools} == {"lane_gold", "search_notes"}
            assert all(t.annotations and t.annotations.readOnlyHint for t in result.tools)
            assert all(t.outputSchema for t in result.tools)
            reply = await session.call_tool("search_notes", {"query": "对位经济差"})
            assert not reply.isError
            assert "review/gold" in reply.content[0].text
            assert any(hit["id"] == "review/gold" for hit in reply.structuredContent["hits"])
            match = json.loads((Path(__file__).parents[2] / "examples" / "cn-match.json").read_text("utf-8"))
            reply = await session.call_tool("lane_gold", {"match": match, "minute": 15})
            assert not reply.isError and reply.structuredContent["gold_delta"] == -410
    asyncio.run(run())


def test_mcp_client_reuses_catalog_for_multiple_calls(monkeypatch):
    original_list = ClientSession.list_tools
    original_call = ClientSession.call_tool
    calls = []

    async def list_tools(self, *args, **kwargs):
        calls.append("list")
        return await original_list(self, *args, **kwargs)

    async def call_tool(self, name, *args, **kwargs):
        calls.append(name)
        return await original_call(self, name, *args, **kwargs)

    monkeypatch.setattr(ClientSession, "list_tools", list_tools)
    monkeypatch.setattr(ClientSession, "call_tool", call_tool)

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "lol_agent.app.mcp"],
                                       env={"LOL_EMBEDDING_MODEL": ""})
        async with MCPClient.stdio(params, allowed_tools={"search_notes"}) as client:
            assert set(client.tools) == {"search_notes"}
            with pytest.raises(KeyError):
                await client.call_tool("lane_gold", {})
            tool = mcp_tool(client, "search_notes")
            assert "query" in tool.args_schema["properties"]
            result = await tool.ainvoke({"query": "对位经济差"})
            assert any(hit["id"] == "review/gold" for hit in result["hits"])
            result = await client.call_tool("search_notes", {"query": "对位经济差"})
            assert not result.isError

    asyncio.run(run())
    assert calls == ["list", "search_notes", "search_notes"]


def test_mcp_streamable_http_roundtrip(tmp_path):
    async def run():
        mcp = server(Settings.from_env({"LOL_DATA_DIR": str(tmp_path)}))
        mcp.settings.stateless_http = True
        mcp.settings.json_response = True
        http = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), log_level="warning"))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            serving = asyncio.create_task(http.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not http.started:
                        await asyncio.sleep(0.02)
                async with MCPClient.streamable_http(f"http://127.0.0.1:{port}/mcp",
                                                     allowed_tools={"search_notes"}) as client:
                    result = await mcp_tool(client, "search_notes").ainvoke({"query": "对位经济差"})
                    assert any(hit["id"] == "review/gold" for hit in result["hits"])
            finally:
                http.should_exit = True
                await serving

    asyncio.run(run())
