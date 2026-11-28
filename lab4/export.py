"""Export actual Workflow histories, agent traces, complete corpus records and L0 navigation."""
import asyncio
import json
import os
import shutil
from pathlib import Path

from temporalio.client import Client

from lab1.agent import Trace
from lab1.workspace import digest
from lab2.state import TaskDB
from lab3.corpus import Corpus
from lab3.rpc import CorpusRPC
from .store import Automation


async def export(root, corpus_id="lab4_demo"):
    db, store, corpus = TaskDB(root), Automation(root), Corpus(root, corpus_id)
    output = store.ws.path("lab4_results")
    output.mkdir(exist_ok=True)
    docs = corpus.documents()
    with (output / "l1.jsonl").open("w", encoding="utf-8") as l1, (output / "l2.jsonl").open("w", encoding="utf-8") as l2:
        for doc in docs:
            l1.write(json.dumps(doc)+"\n")
            fragments = corpus.fragments(doc["document_id"])
            assert "".join(f["text"] for f in fragments) == store.ws.path(doc["current_path"]).read_bytes().decode("utf-8")
            assert corpus.es.get(index=corpus.index("L1"), id=doc["document_id"])["_source"]["content_hash"] == doc["content_hash"]
            remote = corpus.es.mget(index=corpus.index("L2"), ids=[f["fragment_id"] for f in fragments])["docs"]
            texts = {r["_id"]: r["_source"]["text"] for r in remote if r.get("found")}
            for fragment in fragments:
                corpus.fragment(fragment["fragment_id"])
                assert texts[fragment["fragment_id"]] == fragment["text"]
                l2.write(json.dumps(fragment)+"\n")
    l0 = corpus.write_l0()
    assert corpus.es.count(index=corpus.index("L1"))["count"] == len(docs)
    assert corpus.es.count(index=corpus.index("L2"))["count"] == sum(d["fragment_count"] for d in docs)
    (output / "l0.json").write_text(json.dumps(l0, indent=2)+"\n")
    shutil.copyfile(store.ws.path(".corpus/embedding_lock.json"), output / "embedding_lock.json")
    with store.connect() as connection:
        runs = [dict(row) for row in connection.execute("SELECT * FROM runs ORDER BY key")]
        arrivals = [dict(row) for row in connection.execute("SELECT * FROM arrivals ORDER BY key")]
    (output / "arrivals.json").write_text(json.dumps(arrivals, indent=2)+"\n")
    tasks, traces = output / "tasks", output / "traces"
    tasks.mkdir(exist_ok=True)
    traces.mkdir(exist_ok=True)
    summaries = []
    for run in runs:
        task = db.get(run["task"])
        (tasks / (task["id"]+".json")).write_text(json.dumps({k:task[k] for k in ("id", "status", "limits", "usage", "state")}, indent=2)+"\n")
        source = store.ws.path(f".harness/traces/{task['id']}.jsonl")
        if source.exists():
            shutil.copyfile(source, traces / source.name)
        summary = {"workflow_id": run["key"], "task_id": task["id"], "kind": run["kind"], "status": task["status"],
                   "usage": task["usage"], "compactions": task["state"]["compactions"], "reason": task["state"]["reason"]}
        if run["kind"] == "topics":
            summary.update(frozen_documents=len(task["state"]["frozen_documents"]), l1_examined=len(task["state"]["l1_examined"]), assessed=len(task["state"]["assessments"]))
        summaries.append(summary)
    artifact_dir = output / "artifacts"
    artifact_dir.mkdir(exist_ok=True)
    with db.connect() as connection:
        artifacts = [dict(row) for row in connection.execute("SELECT * FROM artifacts")]
    for artifact in artifacts:
        text = db.read_artifact(artifact["id"])
        (artifact_dir / (artifact["id"]+".txt")).write_bytes(text.encode("utf-8"))
    (output / "artifacts.json").write_text(json.dumps([{k:a[k] for k in ("id", "characters", "kind")} for a in artifacts], indent=2)+"\n")
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    histories = output / "histories"
    histories.mkdir(exist_ok=True)
    executions = []
    async for execution in client.list_workflows():
        if execution.id in {run["key"] for run in runs}:
            history = await client.get_workflow_handle(execution.id, run_id=execution.run_id).fetch_history()
            filename = digest((execution.id+":"+execution.run_id).encode())[:24]+".json"
            (histories/filename).write_text(history.to_json(), encoding="utf-8")
            executions.append({"workflow_id": execution.id, "run_id": execution.run_id, "status": execution.status.name, "history": "histories/"+filename})
    rpc = await CorpusRPC(root, corpus_id, Trace(output / "report_navigation.jsonl")).open()
    try:
        cursor, all_reports = None, []
        while True:
            page = await rpc.call("list_reports", page_size=20, cursor=cursor)
            all_reports += page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break
        for report in all_reports:
            offset, chunks = 0, []
            while True:
                part = await rpc.call("read_report", document_id=report["document_id"], offset=offset)
                chunks.append(part["text"])
                offset = part["next_offset"]
                if offset is None:
                    break
            assert "".join(chunks) == store.ws.path(report["current_path"]).read_bytes().decode("utf-8")
    finally:
        await rpc.close()
    result = {"source_documents": len(docs), "l2_fragments": sum(d["fragment_count"] for d in docs),
              "reports": corpus.reports(), "tasks": summaries, "workflow_executions": executions,
              "source_and_index_integrity": True, "report_opened_from_l0": True}
    (output / "verification.json").write_text(json.dumps(result, indent=2)+"\n")
    corpus.close()
    return result


if __name__ == "__main__":
    result = asyncio.run(export(Path.cwd()))
    print(json.dumps({k: result[k] for k in ("source_documents", "l2_fragments", "source_and_index_integrity", "report_opened_from_l0")}, indent=2))
