"""Validate saved live demonstration outcomes against original control sources."""
import json
from pathlib import Path

from lab2.state import TaskDB
from .corpus import Corpus
from .scans import Scans


def verify(root):
    db, corpus = TaskDB(root), Corpus(root)
    try:
        output = corpus.ws.path("lab3_results")
        controls = json.loads(corpus.ws.path("lab3_controls.json").read_text())
        expected = {item["quote"] for item in controls["expected_audit_mentions"]}
        parent = db.get(corpus.ws.path("lab3_main_task.txt").read_text().strip())
        latest = {child["role"]: db.get(child["task_id"]) for child in parent["state"]["children"]}
        latest.update({child["role"]: db.get(child["task_id"]) for child in parent["state"]["children"]
                       if db.get(child["task_id"])["status"] == "completed"})
        deep = latest["deep"]
        assert deep["status"] == "completed" and len(deep["state"]["subquestions"]) >= 2
        assert deep["state"]["search_rounds"] >= 2
        assert all(deep["state"]["navigation"].get(tool) for tool in ("list_l0", "read_l1", "read_l2"))
        source_docs = set()
        for evidence in deep["state"]["evidence"]:
            fragment = corpus.fragment(evidence["fragment_id"])
            assert evidence["quote"] in fragment["text"]
            if fragment["section_title"] != "Preamble":
                source_docs.add(fragment["document_id"])
        assert len(source_docs) >= 2
        coverages = {}
        scan_ids = {"delegated": latest["exhaustive"]["id"],
                    "resumed": corpus.ws.path("lab3_partial_scan_task.txt").read_text().strip()}
        for label, task_id in scan_ids.items():
            scan, task = Scans(corpus).status(task_id), db.get(task_id)
            assert task["status"] == "completed" and scan["complete"]
            assert scan["documents_checked"] == scan["documents_total"] == 8
            assert scan["fragments_checked"] == scan["fragments_total"] == 72
            assert not scan["pending_fragments"] and not scan["issued_fragments"]
            assert len(scan["findings"]) == 24 and {item["quote"] for item in scan["findings"]} == expected
            coverages[label] = {key: scan[key] for key in ("documents_checked", "documents_total", "fragments_checked", "fragments_total", "complete")}
        before = json.loads((output / "partial_scan_before_resume.json").read_text(encoding="utf-8-sig"))
        resumed = db.get(scan_ids["resumed"])
        assert before["status"] == "budget_limited" and not before["coverage"]["complete"]
        assert before["coverage"]["fragments_checked"] == 4
        assert all(resumed["usage"][counter] >= value for counter, value in before["usage"].items())
        children = [db.get(child["task_id"]) for child in parent["state"]["children"]]
        assert all(parent["usage"][counter] >= sum(child["usage"][counter] for child in children)
                   for counter in ("tokens", "steps", "tools"))
        conversation = json.loads((output / "conversation.json").read_text())
        assert "Sources:" in conversation["deep"]["answer"]
        assert any(item["quote"] in conversation["deep"]["answer"] for item in deep["state"]["evidence"])
        assert all(quote in conversation["exhaustive"]["answer"] for quote in expected)
        assert "TXN-042" in conversation["direct"]["answer"] and "Failure boundary" in conversation["followup"]["answer"]
        new = db.get(corpus.ws.path("lab3_new_ingestion_task.txt").read_text().strip())
        repeat = db.get(corpus.ws.path("lab3_repeat_ingestion_task.txt").read_text().strip())
        assert new["status"] == repeat["status"] == "completed"
        assert len(new["state"]["ingested"]) == len(repeat["state"]["ingested"]) == 2
        docs = corpus.documents()
        assert len(docs) == 42 and sum(doc["fragment_count"] for doc in docs) == 378
        result = {"passed": True, "documents": 42, "fragments": 378,
                  "deep_substantive_source_documents": len(source_docs), "exhaustive": coverages,
                  "expected_mentions_per_scan": 24, "partial_before_resume_fragments": 4,
                  "usage_retained": True, "parent_covers_child_usage": True,
                  "repeat_ingestion_no_duplicates": True, "main_answer_retains_all_findings": True}
        (output / "demonstration_checks.json").write_text(json.dumps(result, indent=2) + "\n")
        return result
    finally:
        corpus.close()


if __name__ == "__main__":
    print(json.dumps(verify(Path.cwd()), indent=2))
