from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from lol_agent.core.config import Settings
from lol_agent.domain.review import Match, Minute
from lol_agent.llm.provider import embedding_provider
from lol_agent.rag.retrieval import load_review_notes
from lol_agent.rag.vector_cache import cache_embeddings
from lol_agent.tools.registry import review_tools


def server(settings: Settings | None = None) -> FastMCP:
    mcp = FastMCP("国服复盘工具")
    settings = settings or Settings.load()
    notes = load_review_notes(settings.data_dir)
    embeddings = cache_embeddings(embedding_provider(settings), settings)
    notes_tools = review_tools(None, notes, embeddings, vector_min_score=settings.rag_vector_min_score)
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    @mcp.tool(annotations=read_only, structured_output=True)
    def lane_gold(match: Match, minute: Minute) -> dict[str, Any]:
        """计算调用方提供的对局快照中的个人对位经济差。"""
        return review_tools(match, [], None).invoke("lane_gold", {"minute": minute})

    @mcp.tool(annotations=read_only, structured_output=True)
    def search_notes(query: str) -> dict[str, Any]:
        """检索内置复盘知识并返回引用。"""
        return notes_tools.invoke("search_notes", {"query": query})

    return mcp
