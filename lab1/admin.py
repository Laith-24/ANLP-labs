"""Index setup, reproducible export/reindex, and source-integrity checks."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient

from .agent import unpack_mcp
from .config import PROJECT, workspace_root
from .index_store import IndexStore
from .workspace import Workspace, digest


def verify(workspace: Workspace) -> dict:
    docs = workspace.catalog()["documents"]
    errors, ids, paths = [], set(), set()
    for doc in docs:
        if doc["document_id"] in ids or doc["current_path"] in paths:
            errors.append("Duplicate ID or path: " + doc["current_path"])
        ids.add(doc["document_id"])
        paths.add(doc["current_path"])
        path = workspace.path(doc["current_path"])
        if not path.is_file():
            errors.append("Missing file: " + doc["current_path"])
        elif digest(path.read_bytes()) != doc["content_hash"]:
            errors.append("Changed contents: " + doc["current_path"])
    files = {workspace.relative(p) for p in workspace.path("data").rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt")}
    errors += ["Uncataloged file: " + path for path in sorted(files - paths)]
    return {"ok": not errors, "documents": len(docs), "errors": errors}


def verify_index(workspace: Workspace) -> dict:
    from elasticsearch.helpers import scan
    errors, count, indexed_docs = [], 0, set()
    actual_ids = set()
    with IndexStore(workspace) as store:
        for hit in scan(store.client, index=store.index, query={"query": {"match_all": {}}}):
            record = hit["_source"]
            count += 1
            doc = workspace.document(record["document_id"])
            actual_ids.add(record["excerpt_id"])
            indexed_docs.add(doc["document_id"])
            source = workspace.path(doc["current_path"]).read_bytes()
            lines = source.decode("utf-8").splitlines(keepends=True)
            expected = "".join(lines[record["start_line"] - 1:record["end_line"]])
            if (hit["_id"] != record["excerpt_id"] or record["current_path"] != doc["current_path"]
                    or record["content_hash"] != digest(source) or record["text"] != expected
                    or not record["text"].strip() or doc["indexing_status"] != "indexed"):
                errors.append("Invalid excerpt provenance: " + record["excerpt_id"])
    expected_ids = {key for doc in workspace.catalog()["documents"] for key in doc["excerpt_ids"]}
    if actual_ids != expected_ids:
        errors.append("Index records do not match registered catalog excerpt IDs.")
    return {"ok": not errors, "excerpts": count, "indexed_documents": len(indexed_docs), "errors": errors}


async def reindex(workspace: Workspace, export: Path):
    env = dict(os.environ, WORKSPACE_ROOT=str(workspace.root))
    records = [json.loads(line) for line in export.read_text(encoding="utf-8").splitlines() if line.strip()]
    groups = {}
    for record in records:
        groups.setdefault(record["document_id"], []).append({"start_line": record["start_line"], "end_line": record["end_line"]})
    client = MultiServerMCPClient({"elastic": {"transport": "stdio", "command": sys.executable,
                                             "args": ["-m", "lab1.mcp_server"], "cwd": str(PROJECT), "env": env}})
    async with client.session("elastic") as session:
        for document_id, ranges in groups.items():
            for offset in range(0, len(ranges), 12):
                result = await session.call_tool("upsert_excerpts", {"document_id": document_id, "ranges": ranges[offset:offset + 12]})
                data = unpack_mcp([block.model_dump() for block in result.content])
                if not data["ok"]:
                    raise ValueError("Reindex failed: " + json.dumps(data))
    print(json.dumps({"ok": True, "documents": len(groups), "excerpts": len(records)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init-index", "export", "reindex", "verify"])
    parser.add_argument("--file", type=Path, default=PROJECT / "examples" / "excerpts.jsonl")
    parser.add_argument("--with-index", action="store_true", help="Also validate every indexed excerpt against exact current source lines")
    args = parser.parse_args()
    workspace = Workspace(workspace_root())
    if args.command == "verify":
        result = verify(workspace)
        if args.with_index:
            indexed = verify_index(workspace)
            result.update(ok=result["ok"] and indexed["ok"], index=indexed)
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["ok"] else 1)
    if args.command == "reindex":
        asyncio.run(reindex(workspace, args.file))
        return
    store = IndexStore(workspace)
    store.ensure()
    if args.command == "init-index":
        print(json.dumps({"ok": True, "index": store.index}))
    elif args.command == "export":
        from elasticsearch.helpers import scan
        records = [hit["_source"] for hit in scan(store.client, index=store.index, query={"query": {"match_all": {}}})]
        records.sort(key=lambda r: r["excerpt_id"])
        args.file.parent.mkdir(parents=True, exist_ok=True)
        args.file.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        print(json.dumps({"ok": True, "excerpts": len(records), "output": str(args.file)}))


if __name__ == "__main__":
    main()
