"""Functional evidence: navigation, six methods, complete pagination and integrity."""
import asyncio
import json
from pathlib import Path

from lab1.agent import Trace
from lab2.state import TaskDB
from .corpus import Corpus
from .rpc import CorpusRPC
from .scans import Scans


async def run():
    root = Path.cwd()
    db = TaskDB(root)
    corpus = Corpus(root)
    output = db.workspace.path("lab3_results")
    output.mkdir(exist_ok=True)
    trace = Trace(output / "functional_trace.jsonl")
    controls = json.loads(db.workspace.path("lab3_controls.json").read_text())
    docs = corpus.documents()
    expected = controls["initial_documents"] + controls["new_documents"]
    by_original = {doc["original_path"]: doc for doc in docs}
    indexed = [item for item in expected if item["original_path"] in by_original]
    assert len(docs) >= 40 and sum(doc["fragment_count"] for doc in docs) >= 200
    for item in indexed:
        doc = by_original[item["original_path"]]
        assert item["hash"] == doc["content_hash"]
        parts = corpus.fragments(doc["document_id"])
        original = corpus.ws.path(doc["current_path"]).read_bytes().decode("utf-8")
        assert "".join(part["text"] for part in parts) == original
        for part in parts:
            corpus.fragment(part["fragment_id"])
    exact = by_original[controls["exact_control"]["original_path"]]
    rpc = await CorpusRPC(root, trace=trace).open()
    try:
        # Demonstrate complete L0 pagination, not just a first page statistic.
        ids, cursor = [], None
        while True:
            result = await rpc.call("list_l0", folder="", cursor=cursor, page_size=3)
            ids += [item["document_id"] for item in result["items"]]
            cursor = result["next_cursor"]
            if not cursor:
                break
        assert set(ids) == {doc["document_id"] for doc in docs}
        l1 = await rpc.call("read_l1", document_id=exact["document_id"], page_size=20)
        target_section = next(section for section in l1["sections"]["items"] if "TXN-042" in section["title"])
        l2 = await rpc.call("read_l2", fragment_id=target_section["fragment_ids"][0])
        assert "reserve the document UUID" in l2["text"]
        combinations = []
        for level in ("L1", "L2"):
            fulltext = await rpc.call("fulltext_search", level=level, query="TXN-042", limit=5)
            assert any(hit["document_id"] == exact["document_id"] for hit in fulltext["hits"])
            literal = await rpc.call("grep_search", level=level, pattern="TXN-042", page_size=4)
            assert any(hit["document_id"] == exact["document_id"] for hit in literal["items"])
            semantic = await rpc.call("vector_search", level=level, query=controls["semantic_query"], limit=10)
            assert semantic["hits"] and any("storage" in (hit.get("current_path") or "") for hit in semantic["hits"])
            # Every search mode has an explicit path from its returned control
            # location to original source text, including semantic discovery.
            for hit in (next(hit for hit in fulltext["hits"] if hit["document_id"] == exact["document_id"]),
                        next(hit for hit in literal["items"] if hit["document_id"] == exact["document_id"]),
                        next(hit for hit in semantic["hits"] if "storage" in (hit.get("current_path") or ""))):
                structure = await rpc.call("read_l1", document_id=hit["document_id"], page_size=20)
                fragment_id = hit.get("fragment_id") or structure["sections"]["items"][0]["fragment_ids"][0]
                source = await rpc.call("read_l2", fragment_id=fragment_id)
                assert source["document_id"] == hit["document_id"] and source["text"]
            combinations += [{"level": level, "method": method, "control_match": True}
                             for method in ("fulltext", "grep", "vector")]
        # Every literal match page remains retrievable, including late documents.
        cursor, matches, pages = None, [], 0
        while True:
            result = await rpc.call("grep_search", level="L2", pattern="LIMIT-", folder="data/lab3/audit", cursor=cursor, page_size=2)
            matches += result["items"]
            pages += 1
            cursor = result["next_cursor"]
            if not cursor:
                break
        assert len(matches) == len(controls["expected_audit_mentions"])
        expected_quotes = {item["quote"] for item in controls["expected_audit_mentions"]}
        assert {item["text"] for item in matches} == expected_quotes
        complete_text_pages = {}
        scan_pointer = db.workspace.path("lab3_partial_scan_task.txt")
        if scan_pointer.exists():
            # Reuse the completed frozen scope without altering its visited registry.
            for level in ("L1", "L2"):
                cursor, all_hits, traversed = None, [], 0
                while True:
                    page = await rpc.call("exhaustive_fulltext", task_id=scan_pointer.read_text().strip(),
                                          level=level, query="case", cursor=cursor, page_size=2)
                    all_hits += page["items"]
                    traversed += 1
                    cursor = page["next_cursor"]
                    if not cursor:
                        break
                assert len(all_hits) == page["total"] and len(all_hits) > 2
                assert len({hit.get("fragment_id") or hit["document_id"] for hit in all_hits}) == len(all_hits)
                complete_text_pages[level] = {"pages": traversed, "matches": len(all_hits)}
        result = {"documents": len(docs), "L1": len(docs), "L2": sum(doc["fragment_count"] for doc in docs),
                  "six_combinations": combinations, "complete_l0_pages": (len(ids) + 2) // 3,
                  "audit_mentions": len(matches), "audit_grep_pages": pages, "source_integrity": True,
                  "complete_unranked_fulltext": complete_text_pages}
        (output / "functional_checks.json").write_text(json.dumps(result, indent=2) + "\n")
        manifest = [{key: doc[key] for key in ("document_id", "current_path", "title", "content_hash", "category", "fragment_count")} for doc in docs]
        (output / "frozen_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (output / "l0.json").write_text(json.dumps(corpus.write_l0(), indent=2) + "\n")
        (output / "embedding_lock.json").write_text(db.workspace.path(".corpus/embedding_lock.json").read_text())
        print(json.dumps(result, indent=2))
    finally:
        await rpc.close()
        corpus.close()


if __name__ == "__main__":
    asyncio.run(run())
