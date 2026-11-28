"""Dedicated corpus MCP process: indexing, Elasticsearch search and navigation."""
import atexit
import asyncio
import os
from functools import lru_cache
from typing import Literal

# Load native NumPy/ONNX modules on the process main thread before stdio workers.
# Lazy native imports from an SDK worker can deadlock the Windows DLL loader.
import fastembed  # noqa: F401

from mcp.server.fastmcp import FastMCP

from lab1.config import workspace_root
from lab1.workspace import fail, ok
from .corpus import Corpus
from .scans import Scans
from .search import Search

mcp = FastMCP("lab3-corpus")


@lru_cache(maxsize=1)
def store():
    result = Corpus(workspace_root(), os.getenv("LAB3_CORPUS_ID", "teaching"))
    atexit.register(result.close)
    return result


def execute(fn, *args, **kwargs):
    try:
        return ok(**fn(*args, **kwargs))
    except Exception as exc:
        return fail(exc)


@mcp.tool()
def corpus_upsert(document_id: str, title: str, description: str, summary: str) -> dict:
    """Build complete L1/L2 and real embeddings for a cataloged data file; deterministic IDs make repeat indexing idempotent."""
    return execute(store().upsert, document_id, title, description, summary)


@mcp.tool()
def list_l0(folder: str = "", cursor: str | None = None, page_size: int = 4, document_ids: list[str] | None = None) -> dict:
    """Enumerate L0 documents with IDs and L1 pointers. Follow next_cursor to enumerate all; page size is not a total cap."""
    return execute(store().l0, folder, cursor, page_size, document_ids)


@mcp.tool()
def read_l1(document_id: str, cursor: str | None = None, page_size: int = 4) -> dict:
    """Open one document's L1 description, summary and paginated sections with L2 fragment IDs. L1 is not source evidence."""
    return execute(store().l1, document_id, cursor, page_size)


@mcp.tool()
def read_l2(fragment_id: str, offset: int = 0, length: int = 1200) -> dict:
    """Open exact L2 source text with document/fragment IDs, inclusive lines/pages, neighbors and a return pointer to L1."""
    return execute(store().l2, fragment_id, offset, length)


@mcp.tool()
def read_source_range(document_id: str, start_line: int, end_line: int) -> dict:
    """Return exact inclusive original source lines by stable document ID, checking file hash and root containment."""
    return execute(store().range, document_id, start_line, end_line)


@mcp.tool()
def fulltext_search(level: Literal["L1", "L2"], query: str, folder: str = "", limit: int = 5) -> dict:
    """Ranked Elasticsearch full-text search on L1 summaries/structure or L2 source fragments. Main/deep agents only."""
    return execute(Search(store()).fulltext, level, query, folder, limit)


@mcp.tool()
def grep_search(level: Literal["L1", "L2"], pattern: str, folder: str = "", cursor: str | None = None, page_size: int = 4) -> dict:
    """Case-sensitive literal substring search, never relevance ranking. All matching source lines remain available through cursors."""
    return execute(Search(store()).grep, level, pattern, folder, cursor, page_size)


@mcp.tool()
async def vector_search(level: Literal["L1", "L2"], query: str, folder: str = "", limit: int = 5) -> dict:
    """Semantic Elasticsearch cosine vector search over pinned local BGE embeddings; available on both L1 and L2, never exhaustive."""
    return await asyncio.to_thread(execute, Search(store()).vector, level, query, folder, limit)


@mcp.tool()
def freeze_scope(task_id: str, request: str, folder: str = "", document_ids: list[str] | None = None) -> dict:
    """Freeze all documents and every L2 fragment in a finite L0 scope for a natural-language exhaustive task. No ranking/filter candidates."""
    return execute(Scans(store()).freeze, task_id, request, folder, document_ids)


@mcp.tool()
def configure_scan(task_id: str, literal_pattern: str | None = None) -> dict:
    """Freeze an optional literal verification predicate chosen from the natural-language assignment; semantic assessment still reads all text."""
    return execute(Scans(store()).configure, task_id, literal_pattern)


@mcp.tool()
def scan_next(task_id: str, page_size: int = 4) -> dict:
    """Read the next full-text batch from the complete frozen scope. Unacknowledged batches survive restarts and are returned again."""
    return execute(Scans(store()).next, task_id, page_size)


@mcp.tool()
def scan_assess(task_id: str, assessments: list[dict]) -> dict:
    """Acknowledge every issued fragment with comment and exact-source findings. Missing fragments or literal mentions are rejected atomically."""
    return execute(Scans(store()).assess, task_id, assessments)


@mcp.tool()
def scan_status(task_id: str) -> dict:
    """Return durable coverage, pending fragments, findings and complete/partial state for a frozen all-part traversal."""
    return execute(Scans(store()).status, task_id)


@mcp.tool()
def exhaustive_fulltext(task_id: str, level: Literal["L1", "L2"], query: str, cursor: str | None = None, page_size: int = 4) -> dict:
    """Complete Boolean full-text traversal within the frozen scope. Stable-ID pagination, no relevance sort, top-k or total-result cap."""
    scope = Scans(store()).status(task_id)
    return execute(Search(store()).fulltext_all, level, query, [d["document_id"] for d in scope["scope"]], cursor, page_size)


@mcp.tool()
def exhaustive_grep(task_id: str, level: Literal["L1", "L2"], pattern: str, cursor: str | None = None, page_size: int = 4) -> dict:
    """Complete literal traversal in the frozen scope. Follow every page; no ranked search or vector filtering is available."""
    scope = Scans(store()).status(task_id)
    return execute(Search(store()).grep, level, pattern, "", cursor, page_size, [d["document_id"] for d in scope["scope"]])


@mcp.tool()
def list_reports(cursor: str | None = None, page_size: int = 5) -> dict:
    """List all separate L0 topic reports, including partial reports and history, with complete pagination."""
    from .corpus import paginate
    from lab1.workspace import digest
    return execute(paginate, store().reports(), cursor, page_size, digest((store().corpus_id + ':reports').encode()))


@mcp.tool()
def read_report(document_id: str, offset: int = 0, length: int = 3000) -> dict:
    """Open an L0 report by stable document ID; validates its published hash and allows reading all ranges."""
    return execute(store().read_report, document_id, offset, length)


if __name__ == "__main__":
    mcp.run(transport="stdio")
