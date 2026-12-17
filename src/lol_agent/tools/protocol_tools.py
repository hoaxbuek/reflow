from copy import deepcopy

import httpx
from langchain_core.tools import StructuredTool, ToolException
from mcp.shared.exceptions import McpError

from lol_agent.protocols.mcp.client import MCPClient


def mcp_tool(client: MCPClient, name: str) -> StructuredTool:
    """Expose one allowed MCP tool to an async LangChain workflow."""
    definition = client.tools[name]

    async def invoke(**arguments):
        try:
            result = await client.call_tool(name, arguments)
        except (McpError, TimeoutError, httpx.HTTPError) as exc:
            raise ToolException(f"MCP 工具请求失败：{name}") from exc
        if result.isError:
            raise ToolException(f"MCP 工具执行失败：{name}")
        if (structured := getattr(result, "structuredContent", None)) is not None:
            return structured
        return [block.model_dump(mode="json", by_alias=True, exclude_none=True) for block in result.content]

    return StructuredTool.from_function(name=name, description=definition.description or name, coroutine=invoke,
                                        args_schema=deepcopy(definition.inputSchema), infer_schema=False)
