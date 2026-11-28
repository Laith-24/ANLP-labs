"""Separate stdio MCP process. Elasticsearch never runs in an ordinary agent tool."""
from mcp.server.fastmcp import FastMCP

from .config import workspace_root
from .index_store import IndexStore, LineRange
from .workspace import Workspace, fail

mcp = FastMCP("lab1-elasticsearch")


def store():
    return IndexStore(Workspace(workspace_root()))


@mcp.tool()
def upsert_excerpts(document_id: str, ranges: list[LineRange]) -> dict:
    """Index chosen exact inclusive 1-based line ranges from an organized document. Stable IDs prevent duplicates; server validates source/hash and builds all metadata."""
    try:
        with store() as index:
            return index.upsert(document_id, ranges)
    except Exception as exc:
        return fail(exc)


@mcp.tool()
def search_excerpts(query: str, limit: int = 5) -> dict:
    """Search Elasticsearch excerpts lexically. Returns exact text, source path, line range, hash and document_id."""
    try:
        with store() as index:
            return index.search(query, limit)
    except Exception as exc:
        return fail(exc)


@mcp.tool()
def sync_document(document_id: str) -> dict:
    """Retry synchronization of all indexed excerpt paths/categories after a move. Catalog remains pending_sync on failure."""
    try:
        with store() as index:
            return index.sync(document_id)
    except Exception as exc:
        return fail(exc)


if __name__ == "__main__":
    mcp.run(transport="stdio")
