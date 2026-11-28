"""SQLite task state, conservative reservations and content-addressed artifacts."""
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lab1.workspace import Workspace


class StopTask(Exception):
    def __init__(self, reason, status="budget_limited"):
        self.reason, self.status = reason, status
        super().__init__(reason)


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tokens: int = Field(default=250000, ge=100)
    steps: int = Field(default=100, ge=1)
    tools: int = Field(default=160, ge=1)
    search_calls: int = Field(default=8, ge=0)
    http_requests: int = Field(default=25, ge=0)
    working_context: int = Field(default=22000, ge=1000)
    output_tokens: int = Field(default=1000, ge=64, le=4096)
    tool_chars: int = Field(default=1400, ge=500, le=5000)
    step_chars: int = Field(default=5600, ge=1000, le=20000)
    calls_per_step: int = Field(default=4, ge=1, le=6)
    deadline_seconds: int = Field(default=1800, ge=1)
    request_timeout: float = Field(default=20, ge=0.01, le=60)
    retries: int = Field(default=1, ge=0, le=3)
    download_bytes: int = Field(default=524288, ge=1024, le=2097152)

    @model_validator(mode="after")
    def aggregate(self):
        if self.tool_chars * self.calls_per_step > self.step_chars:
            raise ValueError("calls_per_step * tool_chars must fit step_chars")
        return self


def initial_state(request, mode, constraints):
    return {"goal": request, "mode": mode, "constraints": constraints,
            "summary": "", "plan": ["Discover scope/sources", "Read selectively", "Record verifiable evidence", "Compare limitations", "Save overview and omissions"], "progress": [], "ranges": {}, "evidence": [],
            "queries": [], "queue": {}, "artifacts": [], "errors": [], "report": None,
            "compactions": 0, "peak_context": 0, "reason": None, "model_metadata": None}


class TaskDB:
    def __init__(self, root: Path):
        self.workspace = Workspace(root)
        self.root = self.workspace.root
        folder = self.workspace.path(".harness")
        folder.mkdir(exist_ok=True)
        self.path = self.workspace.path(".harness/tasks.sqlite")
        with self.connect() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, root TEXT NOT NULL, status TEXT NOT NULL,
                limits TEXT NOT NULL, usage TEXT NOT NULL, state TEXT NOT NULL,
                created REAL NOT NULL, deadline REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS operations (
                task TEXT, key TEXT, status TEXT, result TEXT,
                PRIMARY KEY(task,key));
              CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY, path TEXT, characters INTEGER, kind TEXT);
              CREATE TABLE IF NOT EXISTS reservations (
                id TEXT PRIMARY KEY, task TEXT, amount INTEGER, actual INTEGER, kind TEXT);
            """)
            if "ancestors" not in {row[1] for row in db.execute("PRAGMA table_info(reservations)")}:
                db.execute("ALTER TABLE reservations ADD COLUMN ancestors TEXT NOT NULL DEFAULT '[]'")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def create(self, request: str, mode: str, limits: Limits, constraints=None, task_id=None):
        task_id = task_id or uuid.uuid4().hex
        usage = {"tokens": 0, "steps": 0, "tools": 0, "search_calls": 0,
                 "http_requests": 0, "compaction_tokens": 0, "failed_attempts": 0, "cache_hits": 0}
        now = time.time()
        with self.transaction() as db:
            db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",
                       (task_id, str(self.root), "queued", limits.model_dump_json(), json.dumps(usage),
                        json.dumps(initial_state(request, mode, constraints or [])), now, now + limits.deadline_seconds))
        return task_id

    def get(self, task_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown task_id in the current working directory.")
        result = dict(row)
        for key in ("limits", "usage", "state"):
            result[key] = json.loads(result[key])
        if Path(result["root"]).resolve() != self.root:
            raise PermissionError("Task root differs from the current working directory.")
        return result

    def update(self, task_id, fn):
        with self.transaction() as db:
            row = dict(db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
            for key in ("state", "usage", "limits"):
                row[key] = json.loads(row[key])
            fn(row)
            db.execute("UPDATE tasks SET status=?,limits=?,usage=?,state=?,deadline=? WHERE id=?",
                       (row["status"], json.dumps(row["limits"]), json.dumps(row["usage"]),
                        json.dumps(row["state"]), row["deadline"], task_id))

    def state(self, task_id, **changes):
        self.update(task_id, lambda row: row["state"].update(changes))

    def control(self, task_id, status, reason):
        def change(row):
            if row["status"] == "completed" and status != "completed":
                raise ValueError("A completed task cannot be resumed; create another task.")
            row["status"] = status
            row["state"]["reason"] = reason
        self.update(task_id, change)

    def check(self, task_id):
        row = self.get(task_id)
        if row["status"] != "running":
            raise StopTask(row["state"].get("reason") or row["status"], row["status"])
        if time.time() >= row["deadline"]:
            raise StopTask("Task deadline reached", "paused")
        if row["state"].get("parent_task_id"):
            with self.connect() as db:
                self.family(db, task_id)
        return row

    def charge(self, task_id, counter, amount=1):
        with self.transaction() as db:
            rows = self.family(db, task_id)
            for row in rows:
                if counter in row["limits"] and row["usage"][counter] + amount > row["limits"][counter]:
                    raise StopTask(f"{counter} budget exhausted for task {row['id']}")
            for row in rows:
                row["usage"][counter] += amount
                db.execute("UPDATE tasks SET usage=? WHERE id=?", (json.dumps(row["usage"]), row["id"]))

    def family(self, db, task_id):
        rows, seen = [], set()
        while task_id:
            if task_id in seen:
                raise ValueError("Cyclic parent task relation.")
            seen.add(task_id)
            found = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if found is None:
                raise ValueError("Missing parent task.")
            row = dict(found)
            for key in ("usage", "limits", "state"):
                row[key] = json.loads(row[key])
            if row["status"] != "running":
                raise StopTask(row["state"].get("reason") or row["status"], "paused" if row["status"] == "completed" else row["status"])
            if time.time() >= row["deadline"]:
                raise StopTask("Task or parent deadline reached", "paused")
            rows.append(row)
            task_id = row["state"].get("parent_task_id")
        return rows

    def reserve(self, task_id, amount, kind):
        reservation = uuid.uuid4().hex
        with self.transaction() as db:
            rows = self.family(db, task_id)
            for row in rows:
                if row["usage"]["tokens"] + amount > row["limits"]["tokens"] or row["usage"]["steps"] + 1 > row["limits"]["steps"]:
                    raise StopTask("LLM token or step budget cannot fit the next call (including parent budget)")
            for row in rows:
                row["usage"]["tokens"] += amount
                row["usage"]["steps"] += 1
                if kind == "compaction":
                    row["usage"]["compaction_tokens"] += amount
                db.execute("UPDATE tasks SET usage=? WHERE id=?", (json.dumps(row["usage"]), row["id"]))
            db.execute("INSERT INTO reservations(id,task,amount,actual,kind,ancestors) VALUES(?,?,?,?,?,?)",
                       (reservation, task_id, amount, None, kind, json.dumps([row["id"] for row in rows[1:]])))
        return reservation

    def reconcile(self, reservation, actual=None, failed=False):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM reservations WHERE id=?", (reservation,)).fetchone()
            if row["actual"] is not None:
                return
            actual = row["amount"] if actual is None else max(0, actual)
            for member in [row["task"], *json.loads(row["ancestors"])]:
                usage = json.loads(db.execute("SELECT usage FROM tasks WHERE id=?", (member,)).fetchone()[0])
                usage["tokens"] += actual - row["amount"]
                if row["kind"] == "compaction":
                    usage["compaction_tokens"] += actual - row["amount"]
                if failed:
                    usage["failed_attempts"] += 1
                db.execute("UPDATE tasks SET usage=? WHERE id=?", (json.dumps(usage), member))
            db.execute("UPDATE reservations SET actual=? WHERE id=?", (actual, reservation))

    def artifact(self, text, kind="tool"):
        artifact_id = hashlib.sha256((kind + "\0" + text).encode()).hexdigest()
        relative = f".harness/artifacts/{artifact_id}.txt"
        path = self.workspace.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            temporary = path.with_suffix(".tmp")
            temporary.write_text(text, encoding="utf-8")
            temporary.replace(path)
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?)", (artifact_id, relative, len(text), kind))
        return {"artifact_id": artifact_id, "path": relative, "characters": len(text), "kind": kind}

    def read_artifact(self, artifact_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown artifact ID.")
        return self.workspace.path(row["path"]).read_text(encoding="utf-8")

    def operation(self, task_id, key):
        with self.connect() as db:
            row = db.execute("SELECT status,result FROM operations WHERE task=? AND key=?", (task_id, key)).fetchone()
        return dict(row) if row else None

    def begin_operation(self, task_id, key):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO operations VALUES(?,?,?,NULL)", (task_id, key, "running"))

    def end_operation(self, task_id, key, result):
        with self.connect() as db:
            db.execute("UPDATE operations SET status='done', result=? WHERE task=? AND key=?", (json.dumps(result), task_id, key))
