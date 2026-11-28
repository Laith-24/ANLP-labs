"""Filesystem stability detector, not a scheduler or replacement task queue."""
import asyncio
import os
import time
from pathlib import Path

from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError

from lab1.agent import Trace
from lab1.workspace import digest
from .store import Automation
from .workflows import IngestionWorkflow


async def submit(client, root, source, source_hash, corpus_id):
    store = Automation(root)
    source_path = store.ws.path(source)
    if not source_path.is_relative_to(store.ws.path("input")) or source_path.suffix.lower() not in (".md", ".txt"):
        raise ValueError("Only completed Markdown/text files under input are allowed")
    key = digest((source + ":" + source_hash).encode())
    scope = digest((str(store.root) + ":" + corpus_id).encode())[:16]
    workflow_id = "lab4-ingest-" + scope + "-" + key
    trace = Trace(store.ws.path("lab4_results/detector.jsonl"))
    with store.connect() as db:
        previous = db.execute("SELECT workflow FROM arrivals WHERE key=?", (key,)).fetchone()
        if previous:
            workflow_id = previous[0]  # retain identities recorded before scope-prefix migration
        db.execute("INSERT OR IGNORE INTO arrivals VALUES(?,?,?,?,?)", (key, source, source_hash, workflow_id, "detected"))
    try:
        await client.start_workflow(IngestionWorkflow.run, {"path": source, "hash": source_hash, "corpus_id": corpus_id},
                                    id=workflow_id, task_queue=os.getenv("TEMPORAL_TASK_QUEUE", "itmo-lab4"),
                                    id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
        outcome = "started"
    except WorkflowAlreadyStartedError:
        outcome = "duplicate_rejected"
    with store.connect() as db:
        db.execute("UPDATE arrivals SET status='started' WHERE key=?", (key,))
    trace.emit("file_event", source=source, content_hash=source_hash, workflow_id=workflow_id, outcome=outcome)
    return workflow_id


async def watch(root, corpus_id, poll=1.0, stable_seconds=2.0, once=False):
    store = Automation(root)
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    trace = Trace(store.ws.path("lab4_results/detector.jsonl"))
    trace.emit("detector_start", process_id=os.getpid(), rescan=True, stable_seconds=stable_seconds)
    seen = {}
    while True:
        for candidate in sorted(store.ws.path("input").rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() not in (".md", ".txt"):
                continue
            try:
                path = store.ws.path(store.ws.relative(candidate))
                stat = path.stat()
                if stat.st_size > 8 * 1024 * 1024:
                    continue
                signature = (stat.st_size, stat.st_mtime_ns)
                prior = seen.get(str(path))
                if not prior or prior[0] != signature:
                    seen[str(path)] = (signature, time.monotonic())
                    continue
                if time.monotonic() - prior[1] < stable_seconds:
                    continue
                raw = path.read_bytes()
                after = path.stat()
                if (after.st_size, after.st_mtime_ns) != signature:
                    continue
                source, source_hash = store.ws.relative(path), digest(raw)
                key = digest((source + ":" + source_hash).encode())
                with store.connect() as db:
                    row = db.execute("SELECT status FROM arrivals WHERE key=?", (key,)).fetchone()
                if not row or row[0] != "started":
                    await submit(client, root, source, source_hash, corpus_id)
            except (FileNotFoundError, PermissionError, ValueError) as exc:
                trace.emit("detector_rejected", error_type=type(exc).__name__)
            except RPCError as exc:
                trace.emit("workflow_start_unavailable", error_type=type(exc).__name__)
        if once and seen and all(time.monotonic()-entry[1] >= stable_seconds for entry in seen.values()):
            return
        await asyncio.sleep(poll)
