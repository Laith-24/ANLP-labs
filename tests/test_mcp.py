"""Real-process MCP tests; integration tests use a fresh dedicated index."""
import json
import os
import sys
import uuid

import pytest
from elasticsearch import Elasticsearch
from langchain_mcp_adapters.client import MultiServerMCPClient

from lab1.agent import unpack_mcp
from lab1.config import PROJECT
from lab1.workspace import Workspace


def settings(root, index):
    return {"elastic": {"transport": "stdio", "command": sys.executable,
                        "args": ["-m", "lab1.mcp_server"], "cwd": str(PROJECT),
                        "env": dict(os.environ, WORKSPACE_ROOT=str(root), ELASTICSEARCH_INDEX=index)}}


async def call(session, name, args):
    result = await session.call_tool(name, args)
    return unpack_mcp([block.model_dump() for block in result.content])


async def test_mcp_discovery_and_unavailable_elastic(tmp_path, monkeypatch):
    monkeypatch.setenv("ELASTICSEARCH_URL", "http://127.0.0.1:1")
    workspace = Workspace(tmp_path / "workspace")
    workspace.path("input/a.txt").write_text("Useful source text.\n", encoding="utf-8")
    doc = workspace.move("input/a.txt", "data/test/a.txt")["data"]["document"]
    async with MultiServerMCPClient(settings(workspace.root, "itmo_lab1_test_unavailable")).session("elastic") as session:
        names = {item.name for item in (await session.list_tools()).tools}
        assert names == {"upsert_excerpts", "search_excerpts", "sync_document"}
        result = await call(session, "upsert_excerpts", {"document_id": doc["document_id"], "ranges": [{"start_line": 1, "end_line": 1}]})
        assert not result["ok"]
        assert workspace.document(doc["document_id"])["indexing_status"] != "indexed"


@pytest.mark.integration
async def test_real_mcp_upsert_search_dedup_move_retry(tmp_path, monkeypatch):
    url = os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")
    es = Elasticsearch(url, request_timeout=2, max_retries=0)
    if not es.ping():
        pytest.skip("Start Elasticsearch to run integration tests.")
    index = "itmo_lab1_test_" + uuid.uuid4().hex
    monkeypatch.setenv("ELASTICSEARCH_URL", url)
    workspace = Workspace(tmp_path / "workspace")
    raw = b"Search course\r\nInverted indexes map terms to documents.\r\nBM25 ranks lexical results.\r\n"
    workspace.path("input/a.txt").write_bytes(raw)
    doc = workspace.move("input/a.txt", "data/courses/a.txt")["data"]["document"]
    args = {"document_id": doc["document_id"], "ranges": [{"start_line": 2, "end_line": 3}]}
    try:
        async with MultiServerMCPClient(settings(workspace.root, index)).session("elastic") as session:
            assert (await call(session, "upsert_excerpts", args))["ok"]
            assert (await call(session, "upsert_excerpts", args))["ok"]
            assert es.count(index=index)["count"] == 1
            result = await call(session, "search_excerpts", {"query": "inverted indexes", "limit": 5})
            hit = result["data"]["hits"][0]
            assert hit["text"] == "".join(raw.decode().splitlines(keepends=True)[1:3])
            assert hit["document_id"] == doc["document_id"] and hit["source_exists"]
            workspace.move(doc["current_path"], "data/projects/a.txt")
            assert workspace.document(doc["document_id"])["indexing_status"] == "pending_sync"
            offline = settings(workspace.root, index)
            offline["elastic"]["env"]["ELASTICSEARCH_URL"] = "http://127.0.0.1:1"
            async with MultiServerMCPClient(offline).session("elastic") as unavailable:
                assert not (await call(unavailable, "sync_document", {"document_id": doc["document_id"]}))["ok"]
            assert workspace.document(doc["document_id"])["indexing_status"] == "pending_sync"
            assert (await call(session, "sync_document", {"document_id": doc["document_id"]}))["ok"]
            hit = (await call(session, "search_excerpts", {"query": "inverted indexes"}))["data"]["hits"][0]
            assert hit["current_path"] == "data/projects/a.txt" and hit["source_exists"]
            assert not workspace.path("data/courses/a.txt").exists()
            assert workspace.path(hit["current_path"]).read_bytes() == raw
            invalid = await call(session, "upsert_excerpts", {"document_id": doc["document_id"], "ranges": [{"start_line": 3, "end_line": 100}]})
            assert not invalid["ok"] and es.count(index=index)["count"] == 1
    finally:
        es.indices.delete(index=index, ignore_unavailable=True)
