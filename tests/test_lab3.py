import json
from pathlib import Path

import pytest

from lab1.workspace import Workspace, digest
from lab2.state import Limits, StopTask, TaskDB
from lab3.corpus import Corpus, fragment_source, paginate
from lab3.scans import Scans


def source_doc(ws, name="a.md", content=None):
    text = content or "# Example\nPreamble.\n\n## First section\nEXACT-42: preserve stable identity.\n\n## Last section\nLIMIT-END: inspect the last part too.\n"
    ws.path("input/" + name).write_text(text, encoding="utf-8")
    doc = ws.move("input/" + name, "data/test/" + name)["data"]["document"]
    return doc, ws.path(doc["current_path"]).read_bytes().decode("utf-8")


def local_corpus(tmp_path):
    ws = Workspace(tmp_path / "root")
    corpus = Corpus(ws.root)
    doc, text = source_doc(ws)
    sections, fragments = fragment_source(doc, text)
    record = {**doc, "corpus_id": "teaching", "summary": "Stable identity and complete final-part inspection.",
              "description": "A test document", "text": "Example EXACT-42", "sections": sections, "fragment_count": len(fragments)}
    with corpus.connect() as db:
        db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)", (doc["document_id"], "teaching", doc["current_path"], doc["content_hash"], doc["original_path"], json.dumps(record)))
        for fragment in fragments:
            db.execute("INSERT INTO fragments VALUES(?,?,?,?)", (fragment["fragment_id"], doc["document_id"], fragment["ordinal"], json.dumps(fragment)))
    return corpus, doc, text, fragments


def test_lab3_full_text_partition_stable_ids_and_navigation(tmp_path):
    corpus, doc, text, fragments = local_corpus(tmp_path)
    assert "".join(f["text"] for f in fragments) == text
    assert fragments == fragment_source(doc, text)[1]
    assert corpus.l0(page_size=1)["total"] == 1
    first = corpus.l1(doc["document_id"], page_size=1)
    assert first["sections"]["next_cursor"]
    page = corpus.l2(fragments[-1]["fragment_id"])
    assert "LIMIT-END" in page["text"] and page["previous_fragment"]
    assert corpus.range(doc["document_id"], fragments[-1]["start_line"], fragments[-1]["end_line"])["text"] == fragments[-1]["text"]
    corpus.ws.path(doc["current_path"]).write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError):
        corpus.fragment(fragments[0]["fragment_id"])
    corpus.close()


def test_lab3_pagination_is_complete_and_cursors_bound_to_query():
    items = list(range(53))
    cursor, observed = None, []
    while True:
        page = paginate(items, cursor, 4, "scope-a")
        observed.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert observed == items
    cursor = paginate(items, None, 4, "scope-a")["next_cursor"]
    with pytest.raises(ValueError):
        paginate(items, cursor, 4, "other-scope")


def test_lab3_frozen_scan_all_parts_and_atomic_missing_mention_rejection(tmp_path):
    corpus, doc, text, fragments = local_corpus(tmp_path)
    scans = Scans(corpus)
    scans.freeze("scan", "Read every part and list every LIMIT- code", folder="data/test")
    scans.configure("scan", "LIMIT-")
    first = scans.next("scan", page_size=1)
    assert first["items"][0]["fragment_id"] == fragments[0]["fragment_id"]
    # Restart keeps the exact issued batch instead of skipping it.
    restored = Scans(Corpus(corpus.root))
    assert restored.next("scan", page_size=4)["items"] == first["items"]
    scans.assess("scan", [{"fragment_id": fragments[0]["fragment_id"], "comment": "Preamble contains no limitation code.", "findings": []}])
    while not scans.status("scan")["complete"]:
        batch = scans.next("scan", page_size=1)
        fragment = batch["items"][0]
        payload = [{"fragment_id": fragment["fragment_id"], "comment": "Read the complete source text.", "findings": []}]
        if "LIMIT-" in fragment["text"]:
            with pytest.raises(ValueError):
                scans.assess("scan", payload)
            assert fragment["fragment_id"] in scans.status("scan")["pending_fragments"]
            line = next(line for line in fragment["text"].splitlines() if "LIMIT-" in line)
            payload[0]["findings"] = [{"quote": line, "interpretation": "Final-part limitation"}]
        scans.assess("scan", payload)
    state = scans.status("scan")
    assert state["documents_checked"] == 1 and state["fragments_checked"] == len(fragments)
    assert len(state["findings"]) == 1 and "LIMIT-END" in state["findings"][0]["quote"]
    restored.corpus.close()
    corpus.close()


def test_lab3_child_spending_is_reserved_and_reconciled_in_parent(tmp_path):
    db = TaskDB(tmp_path)
    parent = db.create("Parent task", "main", Limits(tokens=1500))
    child = db.create("Separate natural-language task", "deep", Limits(tokens=3000))
    db.state(child, parent_task_id=parent)
    db.control(parent, "running", "test")
    db.control(child, "running", "test")
    token = db.reserve(child, 1000, "compaction")
    assert db.get(parent)["usage"]["tokens"] == db.get(child)["usage"]["tokens"] == 1000
    db.reconcile(token, 200)
    assert db.get(parent)["usage"]["tokens"] == db.get(child)["usage"]["tokens"] == 200
    db.charge(child, "tools")
    assert db.get(parent)["usage"]["tools"] == 1
    with pytest.raises(StopTask):
        db.reserve(child, 1400, "agent")
    assert db.get(parent)["usage"]["tokens"] == 200
    db.control(parent, "cancelled", "User cancelled")
    with pytest.raises(StopTask):
        db.charge(child, "tools")


def test_lab3_reindex_complete_records_without_duplicates(tmp_path, monkeypatch):
    import lab3.corpus as module
    ws = Workspace(tmp_path)
    doc, text = source_doc(ws)
    class Encoder:
        def passages(self, texts):
            return [[1.0] + [0.0] * 383 for _ in texts]
    corpus = Corpus(tmp_path, embedder=Encoder())
    rows = {}
    monkeypatch.setattr(corpus, "ensure_indices", lambda: None)
    monkeypatch.setattr(module, "bulk", lambda client, actions, **kwargs: rows.update({(a["_index"], a["_id"]): a["_source"] for a in actions}))
    first = corpus.upsert(doc["document_id"], "Identity guide", "A complete identity and limitations guide", "Stable identity plus final-part limitation, derived from actual source contents.")
    count = len(rows)
    again = corpus.upsert(doc["document_id"], "Identity guide", "A complete identity and limitations guide", "Stable identity plus final-part limitation, derived from actual source contents.")
    assert first == again and len(rows) == count
    assert len(corpus.documents()) == 1
    assert "".join(f["text"] for f in corpus.fragments(doc["document_id"])) == text
    assert corpus.ws.document(doc["document_id"])["corpus_indexing_status"] == "indexed"
    assert corpus.imported(doc["original_path"], doc["content_hash"])["document_id"] == doc["document_id"]
    corpus.close()


def test_lab3_main_preserves_all_exhaustive_findings_and_isolates_turns(tmp_path):
    from lab3.agents import CorpusHarness
    corpus, doc, text, fragments = local_corpus(tmp_path)
    db = TaskDB(corpus.root)
    task_id = db.create("Enumerate every literal finding", "main", Limits())
    findings = [{"fragment_id": fragment["fragment_id"], "quote": line}
                for fragment in fragments for line in fragment["text"].splitlines()
                if "EXACT-42" in line or "LIMIT-END" in line]
    db.state(task_id, user_turn_id="turn-1", delegation_turn="turn-1", role="main",
             last_delegation={"role": "exhaustive", "evidence": findings, "coverage": {"complete": True}})
    harness = CorpusHarness.__new__(CorpusHarness)
    harness.db, harness.task_id, harness.corpus = db, task_id, corpus
    save = harness.result_tools()["save_answer"]
    result = save.invoke({"answer": "Complete source review.", "citations": [findings[0]]})
    assert all(finding["quote"] in result["answer"] for finding in findings)
    assert len(db.get(task_id)["state"]["evidence"]) == len(findings)
    assert db.read_artifact(result["artifact"]["artifact_id"]) == result["answer"]
    # A later unrelated turn cannot reuse the prior completion or silently append it.
    db.state(task_id, user_turn_id="turn-2")
    result = save.invoke({"answer": "No support found for the new question.", "citations": [],
                          "open_questions": ["The new topic has no verified source."]})
    assert "LIMIT-END" not in result["answer"]
    # Compaction anchors keep IDs paired with their exact source text, so a
    # quotation from one case cannot silently migrate to another fragment.
    harness.role, harness.corpus_id = "main", "teaching"
    db.state(task_id, read_fragments={fragments[-1]["fragment_id"]: {"document_id": doc["document_id"]}})
    anchor = harness.anchors()["recent_read_sources"][0]
    assert anchor["fragment_id"] == fragments[-1]["fragment_id"]
    assert "LIMIT-END: inspect the last part too." in anchor["exact_lines"]
    corpus.close()
