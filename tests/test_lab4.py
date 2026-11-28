import json

import pytest

from lab1.workspace import Workspace
from lab2.state import TaskDB
from lab3.corpus import Corpus, fragment_source
from lab4.store import Automation
from lab4.publication import publish
from lab4.topics import TopicHarness


def add_source(root, name):
    ws = Workspace(root)
    ws.path("input/"+name).write_bytes(f"# {name}\n\n## Purpose\nPreserve stable identity for {name}.\n\n## Recovery\nCheck persisted effects before retrying {name}.\n".encode())
    doc = ws.move("input/"+name, "data/lab3/storage/"+name)["data"]["document"]
    raw = ws.path(doc["current_path"]).read_bytes().decode()
    sections, fragments = fragment_source(doc, raw)
    corpus = Corpus(root, "testing")
    record = {**doc, "corpus_id": "testing", "summary": "A source on identity and recovery.", "description": "An original test source", "text": raw,
              "sections": sections, "fragment_count": len(fragments)}
    with corpus.connect() as db:
        db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)", (doc["document_id"], "testing", doc["current_path"], doc["content_hash"], doc["original_path"], json.dumps(record)))
        for f in fragments:
            db.execute("INSERT INTO fragments VALUES(?,?,?,?)", (f["fragment_id"], doc["document_id"], f["ordinal"], json.dumps(f)))
    corpus.close()
    return doc, fragments


def test_lab4_freeze_identity_restart_and_late_arrival(tmp_path):
    add_source(tmp_path, "first.md")
    store = Automation(tmp_path)
    task_id = store.prepare("period-one", "topics", "testing", {"period": "2026-11-28T10:00:00Z"})
    db = TaskDB(tmp_path)
    db.control(task_id, "running", "test")
    reservation = db.reserve(task_id, 1000, "agent")
    db.reconcile(reservation, 600)
    add_source(tmp_path, "later.md")
    assert Automation(tmp_path).prepare("period-one", "topics", "testing", {"period": "different"}) == task_id
    assert len(db.get(task_id)["state"]["frozen_documents"]) == 1
    assert db.get(task_id)["usage"]["tokens"] == 600
    next_id = store.prepare("period-two", "topics", "testing", {"period": "2026-11-28T11:00:00Z"})
    assert len(db.get(next_id)["state"]["frozen_documents"]) == 2


def test_lab4_partial_publication_retry_history_and_source_guards(tmp_path, monkeypatch):
    doc, fragments = add_source(tmp_path, "first.md")
    store, db = Automation(tmp_path), TaskDB(tmp_path)
    task_id = store.prepare("period-one", "topics", "testing", {"period": "2026-11-28T10:00:00Z"})
    db.control(task_id, "budget_limited", "Test budget exhausted")
    original = Workspace.save_catalog
    count = 0
    def fail_once(self, catalog):
        nonlocal count
        count += 1
        if count == 1:
            raise OSError("Simulated crash after file write, before catalog commit")
        return original(self, catalog)
    monkeypatch.setattr(Workspace, "save_catalog", fail_once)
    with pytest.raises(OSError):
        publish(tmp_path, "testing", "period-one", task_id)
    first = publish(tmp_path, "testing", "period-one", task_id)
    assert first == publish(tmp_path, "testing", "period-one", task_id)
    assert first["status"] == "partial" and first["covered"] == 0 and len(first["unread"]) == 1
    corpus = Corpus(tmp_path, "testing")
    assert len(corpus.reports()) == 1 and len(corpus.documents()) == 1
    text = corpus.read_report(first["document_id"])["text"]
    assert "PARTIAL" in text and "UNREAD" in text
    second_id = store.prepare("period-two", "topics", "testing", {"period": "2026-11-28T11:00:00Z"})
    assert len(db.get(second_id)["state"]["frozen_documents"]) == 1  # report excluded
    second = publish(tmp_path, "testing", "period-two", second_id)
    assert corpus.write_l0()["latest_report"] == second["document_id"]
    assert len(corpus.reports()) == 2
    corpus.ws.path(first["current_path"]).write_bytes(b"modified report")
    with pytest.raises(ValueError):
        corpus.read_report(first["document_id"])
    corpus.close()


@pytest.mark.asyncio
async def test_lab4_topic_agent_requires_every_source_and_exact_evidence(tmp_path, monkeypatch):
    first, fragments = add_source(tmp_path, "first.md")
    second, more = add_source(tmp_path, "second.md")
    store, db = Automation(tmp_path), TaskDB(tmp_path)
    task_id = store.prepare("period-one", "topics", "testing", {"period": "2026-11-28T10:00:00Z"})
    monkeypatch.chdir(tmp_path)
    db.control(task_id, "running", "test")
    harness = TopicHarness(tmp_path, task_id)
    class RPC:
        async def call(self, name, **kwargs):
            assert name == "read_l1"
            return harness.corpus.l1(**kwargs)
    harness.rpc = RPC()
    tools = {tool.name: tool for tool in harness.topic_tools()}
    with pytest.raises(ValueError):
        tools["finish_topics"].invoke({"topics": []})
    for _ in range(2):
        view = await tools["topic_next"].ainvoke({})
        section = next(s for s in view["sections"] if s["title"] == "Purpose")
        fragment_id = section["fragment_ids"][0]
        result = harness.corpus.l2(fragment_id)
        harness.observe("read_l2", {"fragment_id": fragment_id}, result)
        quote = next(line for line in result["text"].splitlines() if line.startswith("Preserve"))
        tools["assess_topic"].invoke({"topic": "Stable identity", "description": "Durable identity supports safe retries.",
                                      "citation": {"fragment_id": fragment_id, "quote": quote}})
    db.state(task_id, max_topics=1)
    with pytest.raises(ValueError):
        tools["finish_topics"].invoke({"topics": [{"title": "Identity", "description": "A related identity source.", "document_ids": [doc["document_id"]]} for doc in [first, second]]})
    result = tools["finish_topics"].invoke({"topics": [{"title": "Stable identity", "description": "Two related sources on identity and recovery.",
                                                       "document_ids": [first["document_id"], second["document_id"]]}]})
    assert result["complete"] and harness.completion()[0]
    db.control(task_id, "completed", "Verified all sources")
    published = publish(tmp_path, "testing", "period-one", task_id)
    assert published["status"] == "complete" and published["covered"] == published["total"] == 2
    harness.corpus.close()


@pytest.mark.asyncio
async def test_lab4_detector_rescans_stable_files_ignores_temporary_and_duplicate(tmp_path, monkeypatch):
    from lab4 import detector
    ws = Workspace(tmp_path)
    ws.path("input/done.md").write_text("# Complete source")
    ws.path("input/writing.md.tmp").write_text("unfinished")
    calls = []
    class Client:
        async def start_workflow(self, *args, **kwargs):
            calls.append(kwargs["id"])
    async def connect(*args, **kwargs):
        return Client()
    monkeypatch.setattr(detector.Client, "connect", connect)
    await detector.watch(tmp_path, "testing", poll=.01, stable_seconds=.02, once=True)
    await detector.watch(tmp_path, "testing", poll=.01, stable_seconds=.02, once=True)
    assert len(calls) == 1 and ws.path("input/writing.md.tmp").exists()
    other = Workspace(tmp_path / "independent_root")
    other.path("input/done.md").write_text("# Complete source")
    await detector.watch(other.root, "testing", poll=.01, stable_seconds=.02, once=True)
    assert len(calls) == 2 and calls[0] != calls[1]


@pytest.mark.asyncio
async def test_lab4_ingestion_folder_choice_preserves_filename(tmp_path):
    from types import SimpleNamespace
    from lab1.agent import Trace
    from lab1.tools import make_tools
    from lab1.workspace import digest
    from lab2.state import Limits
    from lab3.ingestion import Ingestion
    ws, db = Workspace(tmp_path), TaskDB(tmp_path)
    ws.path("input/arrival.md").write_bytes(b"# Recovery\nStable identity permits safe retry.\n")
    task_id = db.create("Organize arrival", "ingest", Limits())
    db.state(task_id, ingestion_inputs=[{"source": "input/arrival.md", "hash": digest(ws.path("input/arrival.md").read_bytes())}],
             ingested={}, inspected=[])
    db.control(task_id, "running", "test")
    class RPC:
        async def call(self, name, **kwargs):
            assert name == "corpus_upsert"
            return {"document_id": kwargs["document_id"], "status": "indexed"}
    h = SimpleNamespace(db=db, task_id=task_id, rpc=RPC(), trace=Trace(tmp_path/"trace.jsonl"),
                        corpus=SimpleNamespace(imported=lambda *args: None))
    baseline = SimpleNamespace(workspace=ws, tools=make_tools(ws))
    tools = {t.name:t for t in Ingestion(h, baseline).tools()}
    tools["inspect_inputs"].invoke({})
    await tools["ingest_batch"].ainvoke({"plans": [{"source": "input/arrival.md", "destination": "data/lab3/storage",
        "title": "Recovery", "description": "An incoming recovery note", "summary": "Stable identities support safe external retries."}]})
    assert ws.path("data/lab3/storage/arrival.md").is_file()
    assert not ws.path("input/arrival.md").exists()
    assert ws.catalog()["documents"][0]["original_path"] == "input/arrival.md"
    ws.path("input/second.md").write_text("# Second arrival")
    with pytest.raises(ValueError):
        ws.move("input/second.md", "data/lab3/topic")
    assert ws.path("input/second.md").exists()
