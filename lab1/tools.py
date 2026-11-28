"""Eight typed tools plus selective skill loading."""
import asyncio
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated, Literal

import httpx
from langchain_core.tools import tool
from pydantic import Field, StrictInt

from .workspace import MAX_TEXT, Workspace, fail, ok

PositiveLines = Annotated[StrictInt, Field(ge=1, le=200)]
MatchLimit = Annotated[StrictInt, Field(ge=1, le=50)]


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


async def fetch_page(url: str, timeout: float = 10.0) -> dict:
    try:
        parsed = httpx.URL(url)
        if parsed.scheme not in ("http", "https") or not parsed.host or parsed.username or parsed.password:
            raise ValueError("Use an HTTP(S) URL without embedded credentials.")
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, max_redirects=5, trust_env=False) as client:
            async with client.stream("GET", url) as response:
                status = response.status_code
                if status >= 400:
                    return {"ok": False, "data": {"original_url": url, "final_url": str(response.url), "status": status},
                            "error": {"type": "HTTPError", "message": f"HTTP {status}"}}
                mime = response.headers.get("content-type", "").lower()
                if not any(kind in mime for kind in ("text/", "application/json", "application/xml")):
                    raise ValueError("Only textual HTTP responses are supported.")
                raw, truncated = bytearray(), False
                async for chunk in response.aiter_bytes():
                    room = 64 * 1024 - len(raw)
                    raw.extend(chunk[:room])
                    if len(chunk) > room:
                        truncated = True
                        break
                text = bytes(raw).decode(response.encoding or "utf-8", errors="replace")
                if "html" in mime:
                    parser = PageText()
                    parser.feed(text)
                    text = "".join(parser.parts).strip()
                return ok(original_url=url, final_url=str(response.url), status=status,
                          text=text[:MAX_TEXT], truncated=truncated or len(text) > MAX_TEXT)
    except httpx.TimeoutException:
        return fail(ValueError("HTTP request timed out."))
    except httpx.HTTPError:
        return fail(ValueError("HTTP connection or redirect failure."))
    except Exception as exc:
        return fail(exc)


def make_tools(workspace: Workspace, sync_index=None):
    def safe(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return fail(exc)

    @tool
    def cat(path: str) -> dict:
        """Read a workspace-relative UTF-8 file. Returns text and truncation flag; no paths outside workspace."""
        return safe(workspace.cat, path)

    @tool
    def head(path: str, n: PositiveLines = 20) -> dict:
        """Read the first n lines (1–200), in source order, from a workspace-relative file."""
        return safe(workspace.lines, path, n)

    @tool
    def tail(path: str, n: PositiveLines = 20) -> dict:
        """Read the last n lines (1–200), in source order. An empty file returns empty text."""
        return safe(workspace.lines, path, n, tail=True)

    @tool
    def grep(pattern: str, path: str, recursive: bool = False, max_matches: MatchLimit = 20) -> dict:
        """Find a literal substring in a file/directory; returns 1-based lines, bounded matches and has_more."""
        return safe(workspace.grep, pattern, path, recursive, max_matches)

    @tool
    def ls(path: str = ".") -> dict:
        """List one directory level in stable order, with name, type, size. Always reads live state."""
        return safe(workspace.ls, path)

    @tool
    def write(path: str, content: str, mode: Literal["overwrite", "append"] = "overwrite") -> dict:
        """Write a new UTF-8 artifact, creating parent folders. Source documents and managed catalog are protected."""
        return safe(workspace.write, path, content, mode)

    @tool
    async def move(source: str, destination: str) -> dict:
        """Move input→data or data→data without overwrite. Automatically preserves ID/hash, updates catalog and syncs indexed paths via MCP."""
        result = safe(workspace.move, source, destination)
        if result["ok"] and result["data"]["index_sync_required"]:
            doc = result["data"]["document"]
            try:
                if sync_index is None:
                    raise ValueError("MCP unavailable; indexed path synchronization pending.")
                synced = await sync_index(doc["document_id"])
                result["data"]["index_sync"] = synced
                # The MCP server persists the authoritative status.
                result["data"]["document"] = workspace.document(doc["document_id"])
            except Exception:
                workspace.set_status(doc["document_id"], "pending_sync", indexing_note="Move succeeded; retry sync_document via MCP.")
                result["data"]["index_sync"] = fail(ValueError("Move succeeded; MCP synchronization failed. Retry sync_document."))
        return result

    @tool
    async def web_fetch(url: str) -> dict:
        """Fetch a known HTTP(S) text/HTML page with a 10s timeout, 64 KiB download cap and bounded text output."""
        try:
            return await asyncio.wait_for(fetch_page(url), timeout=15)
        except TimeoutError:
            return fail(ValueError("HTTP total time limit exceeded."))

    @tool
    def load_skill(name: Literal["organize_files", "index_excerpts"]) -> dict:
        """Load the full procedure for one relevant skill on demand. Do not load unrelated skills."""
        path = Path(__file__).resolve().parents[1] / "skills" / name / "SKILL.md"
        return ok(name=name, procedure=path.read_text(encoding="utf-8"))

    tools = [cat, head, tail, grep, ls, write, move, web_fetch, load_skill]
    for item in tools:
        item.handle_validation_error = lambda exc: fail(ValueError("Invalid tool arguments: " + str(exc)))
    return tools
