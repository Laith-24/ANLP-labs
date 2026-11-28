import asyncio
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lab1.tools import fetch_page, make_tools
from lab1.workspace import MAX_TEXT, Workspace, digest


@pytest.fixture
def ws(tmp_path):
    result = Workspace(tmp_path / "workspace")
    result.path("input/one.txt").write_bytes(b"first\r\nneedle second\r\nneedle third\r\n")
    result.path("input/empty.txt").write_bytes(b"")
    return result


def test_read_head_tail_and_empty(ws):
    assert ws.cat("input/one.txt")["data"]["text"].splitlines() == ["first", "needle second", "needle third"]
    assert ws.lines("input/one.txt", 1)["data"]["text"] == "first"
    assert ws.lines("input/one.txt", 2, tail=True)["data"]["text"] == "needle second\nneedle third"
    assert ws.lines("input/empty.txt", 20, tail=True)["data"]["text"] == ""
    assert len(ws.lines("input/one.txt", 200)["data"]["text"].splitlines()) == 3
    for n in (0, -1, True, 1.2, 201):
        with pytest.raises(ValueError):
            ws.lines("input/one.txt", n)
    with pytest.raises(FileNotFoundError):
        ws.cat("input/missing.txt")
    ws.path("input/large.txt").write_text("x" * (MAX_TEXT + 1), encoding="utf-8")
    assert ws.cat("input/large.txt")["data"]["truncated"]


def test_grep_literal_limit_recursion_and_live_ls(ws):
    result = ws.grep("needle", "input", False, 1)["data"]
    assert result["has_more"] and result["matches"][0]["line"] == 2
    assert not ws.grep("needle", "input", False, 2)["data"]["has_more"]
    assert ws.grep("n.*", "input", True, 10)["data"]["matches"] == []
    ws.path("input/sub").mkdir()
    ws.path("input/sub/new.txt").write_text("needle", encoding="utf-8")
    assert len(ws.grep("needle", "input", True, 10)["data"]["matches"]) == 3
    before = ws.ls("input")["data"]["entries"]
    ws.path("input/new.txt").write_text("new", encoding="utf-8")
    after = ws.ls("input")["data"]["entries"]
    assert len(after) == len(before) + 1
    assert [x["name"] for x in after] == sorted([x["name"] for x in after], key=str.casefold)


def test_write_and_source_protection(ws):
    ws.write("artifacts/sub/info.md", "hello", "overwrite")
    ws.write("artifacts/sub/info.md", " world", "append")
    assert ws.read_text("artifacts/sub/info.md") == "hello world"
    with pytest.raises(PermissionError):
        ws.write("input/one.txt", "changed", "overwrite")
    with pytest.raises(PermissionError):
        ws.write("catalog.json", "{}", "overwrite")
    with pytest.raises(ValueError):
        ws.write("artifacts/a", "x", "invalid")


def test_moves_preserve_identity_hash_content_and_handle_conflict(ws):
    original = ws.path("input/one.txt").read_bytes()
    first = ws.move("input/one.txt", "data/courses/one.txt")["data"]["document"]
    assert not ws.path("input/one.txt").exists()
    assert ws.path(first["current_path"]).read_bytes() == original
    second = ws.move(first["current_path"], "data/projects/one.txt")["data"]["document"]
    assert first["document_id"] == second["document_id"]
    assert first["content_hash"] == second["content_hash"] == digest(original)
    with pytest.raises(FileExistsError):
        ws.move("input/empty.txt", second["current_path"])
    assert ws.path("input/empty.txt").exists()
    assert ws.path(second["current_path"]).read_bytes() == original
    empty = ws.move("input/empty.txt", "data/uncategorized/empty.txt")["data"]["document"]
    assert empty["indexing_status"] == "empty" and empty["indexing_note"]


def test_parallel_moves_do_not_lose_catalog_entries(ws):
    from concurrent.futures import ThreadPoolExecutor
    for number in range(8):
        ws.path(f"input/file_{number}.txt").write_text(str(number), encoding="utf-8")
    def move_one(number):
        # Independent instances reproduce the catalog race across tool contexts.
        return Workspace(ws.root).move(f"input/file_{number}.txt", f"data/test/file_{number}.txt")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(move_one, range(8)))
    assert all(result["ok"] for result in results)
    assert len(ws.catalog()["documents"]) == 8


@pytest.mark.parametrize("path", ["../outside.txt", "input/../../outside", "C:/Windows/win.ini", "/etc/passwd", "input/x:stream"])
def test_path_escapes_rejected(ws, path):
    with pytest.raises(PermissionError):
        ws.path(path)


def test_escaping_symlink(ws, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    link = ws.root / "input" / "escape.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        if os.name != "nt":
            raise
        import subprocess
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        (outside_dir / "private.txt").write_text("private", encoding="utf-8")
        # A Windows junction tests the same resolve()/containment boundary without symlink privilege.
        junction = ws.root / "input" / "escape-dir"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside_dir)], check=True, capture_output=True)
        with pytest.raises(PermissionError):
            ws.cat("input/escape-dir/private.txt")
    else:
        with pytest.raises(PermissionError):
            ws.cat("input/escape.txt")


async def test_typed_tool_errors_and_failed_index_sync(ws):
    tools = {t.name: t for t in make_tools(ws)}
    assert len(tools) == 9
    invalid = await tools["head"].ainvoke({"path": "input/one.txt", "n": 0})
    assert not (json.loads(invalid) if isinstance(invalid, str) else invalid)["ok"]
    doc = ws.move("input/one.txt", "data/courses/one.txt")["data"]["document"]
    ws.set_status(doc["document_id"], "indexed", excerpt_ids=["test-id"])
    moved = await tools["move"].ainvoke({"source": doc["current_path"], "destination": "data/projects/one.txt"})
    assert moved["ok"] and not moved["data"]["index_sync"]["ok"]
    assert ws.document(doc["document_id"])["indexing_status"] == "pending_sync"
    assert ws.path("data/projects/one.txt").exists()
    skill = await tools["load_skill"].ainvoke({"name": "organize_files"})
    assert "procedure" in skill["data"]


async def test_tool_error_trace(ws, request):
    tools = {t.name: t for t in make_tools(ws)}
    calls = [("cat", {"path": "input/missing.txt"}),
             ("cat", {"path": "../outside.txt"}),
             ("head", {"path": "input/one.txt", "n": 0}),
             ("move", {"source": "input/one.txt", "destination": "data/courses/one.txt"}),
             ("move", {"source": "input/empty.txt", "destination": "data/courses/one.txt"}),
             ("tail", {"path": "input/empty.txt", "n": 10})]
    events = []
    for name, args in calls:
        result = await tools[name].ainvoke(args)
        events.append({"event": "tool_check", "tool": name, "arguments": args, "result": result})
    assert [event["result"]["ok"] for event in events] == [False, False, False, True, False, True]
    destination = request.config.getoption("--evidence-dir")
    if destination:
        from pathlib import Path
        folder = Path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "tool_errors.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow":
            time.sleep(0.2)
        self.send_response(404 if self.path == "/missing" else 200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        try:
            self.wfile.write(b"<h1>Example</h1><script>hidden</script><p>Useful text</p>" if self.path != "/large" else b"x" * 70000)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *args):
        pass


async def test_web_success_error_timeout_and_cap():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        page = await fetch_page(url)
        assert page["ok"] and "Useful text" in page["data"]["text"] and "hidden" not in page["data"]["text"]
        missing = await fetch_page(url + "/missing")
        assert not missing["ok"] and missing["data"]["status"] == 404
        timeout = await fetch_page(url + "/slow", timeout=0.01)
        assert not timeout["ok"] and "timed out" in timeout["error"]["message"]
        assert (await fetch_page(url + "/large"))["data"]["truncated"]
        assert not (await fetch_page("file:///etc/passwd"))["ok"]
    finally:
        await asyncio.to_thread(server.shutdown)
        server.server_close()
