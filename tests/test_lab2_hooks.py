import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from lab2.engine import Harness
from lab2.state import Limits, StopTask, TaskDB


class Summarizer:
    async def ainvoke(self, messages):
        return AIMessage(content="Retained constraints and verified evidence remain in durable anchors. Continue unresolved work.")


async def test_lab2_compaction_preserves_user_pairs_facts_and_original_artifact(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = TaskDB(tmp_path)
    constraints = [f"Constraint {n}" for n in range(5)]
    task_id = db.create("Research the corpus", "local", Limits(working_context=12000), constraints)
    db.control(task_id, "running", "test")
    db.state(task_id, evidence=[{"evidence_id": str(n), "quote": f"Verified fact {n}", "path": "data/a.md", "page": n + 1} for n in range(5)])
    harness = Harness(tmp_path, task_id)
    harness.schemas, harness.window, harness.compactor = [], 262144, Summarizer()
    artifact = db.artifact("original source content " * 200, "source")
    messages = [HumanMessage(content="Research the corpus", id="goal"), AIMessage(content="old analysis " * 2000, id="old"),
                AIMessage(content="", id="call", tool_calls=[{"name": "artifact_read", "args": {"artifact_id": artifact["artifact_id"]}, "id": "paired"}]),
                ToolMessage(content=json.dumps({**artifact, "text": "source text " * 80, "offset": 0, "next_offset": 800}), tool_call_id="paired", id="result")]
    result = await harness.before_model({"messages": messages})
    kept = result["messages"][1:]
    assert any(isinstance(m, HumanMessage) for m in kept)
    assert [call["id"] for m in kept if isinstance(m, AIMessage) for call in m.tool_calls] == ["paired"]
    assert [m.tool_call_id for m in kept if isinstance(m, ToolMessage)] == ["paired"]
    tool = next(m for m in kept if isinstance(m, ToolMessage))
    assert json.loads(tool.content)["artifact_id"] == artifact["artifact_id"]
    assert db.get(task_id)["state"]["constraints"] == constraints
    assert len(harness.anchors()["evidence"]) == 5
    await harness.before_model({"messages": [kept[0], AIMessage(content="more history " * 2000), *kept[1:]]})
    assert db.get(task_id)["state"]["compactions"] == 2


async def test_lab2_batch_output_bound_and_completion_checks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = TaskDB(tmp_path)
    task_id = db.create("Research", "web", Limits())
    db.control(task_id, "running", "test")
    harness = Harness(tmp_path, task_id)
    calls = [{"id": str(i), "name": "ls", "args": {"path": "data"}} for i in range(9)]
    result = await harness.after_model({"messages": [AIMessage(content="", id="batch", tool_calls=calls)]})
    assert len(result["messages"][0].tool_calls) == 4
    assert 4 * harness.limits.tool_chars <= harness.limits.step_chars
    assert not harness.completion()[0]
    db.control(task_id, "cancelled", "user")
    with pytest.raises(StopTask):
        db.reserve(task_id, 10, "agent")


def test_lab2_duplicate_source_contents_do_not_inflate_coverage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = TaskDB(tmp_path)
    task_id = db.create("Research", "web", Limits())
    artifact = db.artifact("SQLite is a database with durable storage and transaction support for applications.", "web_source")
    db.state(task_id, queue={"https://source.test/a": {"url": "https://source.test/a", "status": "done", "artifact_id": artifact["artifact_id"]},
                             "https://source.test/alias": {"url": "https://source.test/alias", "status": "done", "artifact_id": artifact["artifact_id"]}},
             evidence=[{"url": "https://source.test/a", "artifact_id": artifact["artifact_id"], "quote": "SQLite is a database"}])
    harness = Harness(tmp_path, task_id)
    assert harness.fetched_candidates(db.get(task_id)["state"]) == []
    assert not harness.completion()[0]


async def test_lab2_completion_stops_before_another_model_request(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = TaskDB(tmp_path)
    task_id = db.create("Study sources", "local", Limits())
    db.control(task_id, "running", "test")
    report = db.artifact("Cited overview", "overview")
    db.state(task_id, report=report, evidence=[{"document_id": str(i % 3), "page": page, "quote": f"Verified source fact {i}"}
                                             for i, page in enumerate((1, 250, 500, 125, 375))])
    harness = Harness(tmp_path, task_id)
    with pytest.raises(StopTask) as stopped:
        await harness.before_model({"messages": [HumanMessage(content="Continue")]})
    assert stopped.value.status == "completed"
    assert db.get(task_id)["usage"]["steps"] == 0
