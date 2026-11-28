"""Small durable identities; large texts remain in the shared harness artifacts."""
import json
import sqlite3
from pathlib import Path

from lab1.workspace import Workspace, digest
from lab2.state import TaskDB, Limits
from lab3.corpus import Corpus
from lab3.cli import limits_for


class Automation:
    def __init__(self, root):
        self.ws = Workspace(root)
        self.root = self.ws.root
        self.ws.path(".automation").mkdir(exist_ok=True)
        self.path = self.ws.path(".automation/state.sqlite")
        with self.connect() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS arrivals (key TEXT PRIMARY KEY, path TEXT, hash TEXT, workflow TEXT, status TEXT);
              CREATE TABLE IF NOT EXISTS runs (key TEXT PRIMARY KEY, task TEXT, kind TEXT, metadata TEXT);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def prepare(self, key, kind, corpus_id, metadata, overrides=None):
        task_id = digest((kind + ":" + key).encode())[:32]
        taskdb = TaskDB(self.root)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runs WHERE key=?", (key,)).fetchone()
            if row:
                return row["task"]
            if kind == "ingest":
                source, source_hash = metadata["path"], metadata["hash"]
                if digest(self.ws.path(source).read_bytes()) != source_hash:
                    raise ValueError("Incoming file changed after stable detection")
                goal = "Inspect the allowed input, organize by actual contents, preserve bytes and index complete L0/L1/L2."
                state = dict(role="ingest", corpus_id=corpus_id, incoming_folder="input",
                             ingestion_inputs=[{"source": source, "hash": source_hash}], ingested={}, inspected=[], children=[])
            else:
                max_topics = metadata.get("max_topics", 5)
                if isinstance(max_topics, bool) or not isinstance(max_topics, int) or not 1 <= max_topics <= 20:
                    raise ValueError("max_topics must be an integer from 1 to 20")
                corpus = Corpus(self.root, corpus_id)
                try:
                    scope = [{k: doc[k] for k in ("document_id", "current_path", "title", "content_hash")} for doc in corpus.documents()]
                finally:
                    corpus.close()
                goal = "Read L1 for EVERY frozen source document, derive related topics, read L2 evidence, merge related topics and save a source-backed corpus topic report. Generated reports are excluded."
                state = dict(role="topics", corpus_id=corpus_id, frozen_documents=scope,
                             period=metadata["period"], workflow_id=key, assessments={}, issued_document=None,
                             l1_examined=[], children=[], max_topics=max_topics)
            # A crash between the two SQLite commits reuses the same deterministic task ID.
            with taskdb.connect() as tasks:
                exists = tasks.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not exists:
                limits = limits_for("ingest" if kind == "ingest" else "topics", {
                    "tokens": 400000, "steps": 160, "tools": 240, "working_context": 32000,
                    "output_tokens": 1800, "request_timeout": 60, "deadline_seconds": 7200, **(overrides or {})})
                taskdb.create(goal, kind, limits, task_id=task_id)
            if not exists or not taskdb.get(task_id)["state"].get("role"):
                taskdb.state(task_id, **state)
            db.execute("INSERT INTO runs VALUES(?,?,?,?)", (key, task_id, kind, json.dumps(metadata)))
        return task_id

    def task(self, key):
        with self.connect() as db:
            row = db.execute("SELECT task FROM runs WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
