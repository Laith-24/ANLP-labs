"""Export generated corpus records, coverage and technical task traces."""
import argparse
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path

from lab2.state import TaskDB
from lab1.config import load_environment
from .corpus import Corpus
from .scans import Scans


def task_summary(db, task_id):
    task = db.get(task_id)
    trace_path = db.workspace.path(f".harness/traces/{task_id}.jsonl")
    events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    reservations = [event for event in events if event["event"] == "llm_reserved"]
    assert all(event["input_estimate"] + event["output_reservation"] <= event["working_window"] <= event["actual_window"] for event in reservations)
    return {"task_id": task_id, "role": task["state"]["role"], "status": task["status"], "usage": task["usage"],
            "compactions": task["state"]["compactions"], "reason": task["state"]["reason"],
            "peak_context_estimate": max((event["input_estimate"] + event["output_reservation"] for event in reservations), default=0),
            "model_requests_by_kind": dict(Counter(event.get("kind", "agent") for event in reservations)),
            "tool_calls_by_name": dict(Counter(event["tool"] for event in events if event["event"] == "tool_result")),
            "recorded_errors": sum(event["event"] in ("llm_error", "tool_error") for event in events),
            "process_ids": list(dict.fromkeys(event["process_id"] for event in events if event["event"] == "run_start"))}


def export(root):
    load_environment()
    db = TaskDB(root)
    corpus = Corpus(root)
    output = db.workspace.path("lab3_results")
    output.mkdir(exist_ok=True)
    docs = corpus.documents()
    controls = json.loads(db.workspace.path("lab3_controls.json").read_text())
    count = 0
    with (output / "l1.jsonl").open("w", encoding="utf-8") as l1, (output / "l2.jsonl").open("w", encoding="utf-8") as l2:
        for doc in docs:
            l1.write(json.dumps(doc, ensure_ascii=False) + "\n")
            fragments = corpus.fragments(doc["document_id"])
            assert "".join(fragment["text"] for fragment in fragments) == corpus.ws.path(doc["current_path"]).read_bytes().decode("utf-8")
            es_l1 = corpus.es.get(index=corpus.index("L1"), id=doc["document_id"])["_source"]
            assert es_l1["content_hash"] == doc["content_hash"]
            remote = corpus.es.mget(index=corpus.index("L2"), ids=[fragment["fragment_id"] for fragment in fragments])["docs"]
            assert all(item.get("found") for item in remote)
            remote_texts = {item["_id"]: item["_source"]["text"] for item in remote}
            for fragment in fragments:
                corpus.fragment(fragment["fragment_id"])
                assert remote_texts[fragment["fragment_id"]] == fragment["text"]
                l2.write(json.dumps(fragment, ensure_ascii=False) + "\n")
                count += 1
            # Recovery metadata is marked only after every local/remote source part verifies.
            catalog = corpus.ws.document(doc["document_id"])
            corpus.ws.set_status(doc["document_id"], catalog["indexing_status"], corpus_indexing_status="indexed",
                                 corpus_id=corpus.corpus_id, l1_id=doc["document_id"], l2_fragments=len(fragments))
    assert corpus.es.count(index=corpus.index("L1"))["count"] == len(docs)
    assert corpus.es.count(index=corpus.index("L2"))["count"] == count
    (output / "l0.json").write_text(json.dumps(corpus.write_l0(), indent=2) + "\n")
    (output / "frozen_manifest.json").write_text(json.dumps([{key: doc[key] for key in ("document_id", "current_path", "title", "content_hash", "category", "fragment_count")} for doc in docs], indent=2) + "\n")
    shutil.copyfile(db.workspace.path(".corpus/embedding_lock.json"), output / "embedding_lock.json")
    (output / "controls.json").write_text(json.dumps(controls, indent=2) + "\n")
    tasks = {}
    pointers = {"ingestion": "lab3_ingestion_task.txt", "main": "lab3_main_task.txt", "resumed_scan": "lab3_partial_scan_task.txt"}
    for label in ("new_ingestion", "repeat_ingestion"):
        transcript = db.workspace.path(f".harness/lab3_{label}.jsonl")
        if transcript.exists():
            first = json.loads(transcript.read_text(encoding="utf-8-sig").splitlines()[0])
            pointer = f"lab3_{label}_task.txt"
            db.workspace.path(pointer).write_text(first["task_id"] + "\n")
            pointers[label] = pointer
    for label, pointer in pointers.items():
        if not db.workspace.path(pointer).exists():
            continue
        task_id = db.workspace.path(pointer).read_text().strip()
        task = db.get(task_id)
        tasks[label] = task_summary(db, task_id)
        state = {key: task[key] for key in ("id", "status", "limits", "usage", "state")}
        (output / f"{label}_state.json").write_text(json.dumps(state, indent=2) + "\n")
        shutil.copyfile(db.workspace.path(f".harness/traces/{task_id}.jsonl"), output / f"{label}_trace.jsonl")
        if task["state"].get("report"):
            artifact = task["state"]["report"]
            (output / f"{label}_result.json").write_text(db.read_artifact(artifact["artifact_id"]), encoding="utf-8")
        if label == "main":
            latest_children = {child["role"]: child["task_id"] for child in task["state"].get("children", [])}
            latest_children.update({child["role"]: child["task_id"] for child in task["state"].get("children", [])
                                    if db.get(child["task_id"])["status"] == "completed"})
            for child in task["state"].get("children", []):
                child_id = child["task_id"]
                key = child["role"] if latest_children[child["role"]] == child_id else f"{child['role']}_{child_id[:8]}"
                tasks[key] = task_summary(db, child_id)
                child_task = db.get(child_id)
                (output / f"{key}_state.json").write_text(json.dumps({k: child_task[k] for k in ("id", "status", "limits", "usage", "state")}, indent=2) + "\n")
                shutil.copyfile(db.workspace.path(f".harness/traces/{child_id}.jsonl"), output / f"{key}_trace.jsonl")
                if child_task["state"].get("report"):
                    (output / f"{key}_result.json").write_text(db.read_artifact(child_task["state"]["report"]["artifact_id"]), encoding="utf-8")
                if child["role"] == "exhaustive":
                    coverage = Scans(corpus).status(child_id)
                    (output / f"{key}_coverage.json").write_text(json.dumps(coverage, indent=2) + "\n")
        if task["state"]["role"] == "exhaustive":
            scan = Scans(corpus).status(task_id)
            (output / f"{label}_coverage.json").write_text(json.dumps(scan, indent=2) + "\n")
            tasks[label]["coverage"] = {key: scan[key] for key in ("documents_total", "documents_checked", "fragments_total", "fragments_checked", "complete")}
    before = output / "partial_scan_before_resume.json"
    if before.exists():
        record = json.loads(before.read_text(encoding="utf-8-sig"))
        record["root"] = "."
        before.write_text(json.dumps(record, indent=2) + "\n")
    result = {"L0_documents": len(docs), "L1_documents": len(docs), "L2_fragments": count,
              "source_and_index_integrity": True, "delegation_mode": "blocking", "tasks": tasks}
    conversations = {}
    for label, filename in {"direct": "lab3_main_first", "followup": "lab3_main_followup",
                            "deep": "lab3_main_deep_verified", "exhaustive": "lab3_main_exhaustive"}.items():
        path = db.workspace.path(f".harness/{filename}.jsonl")
        if path.exists() and path.stat().st_size:
            conversations[label] = json.loads(path.read_text(encoding="utf-8-sig").splitlines()[-1])
    (output / "conversation.json").write_text(json.dumps(conversations, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    secrets = [value for name, value in os.environ.items()
               if any(part in name.upper() for part in ("KEY", "TOKEN", "PASSWORD")) and len(value) >= 6]
    for path in output.iterdir():
        if path.suffix in (".json", ".jsonl", ".md"):
            text = path.read_text(encoding="utf-8-sig")
            for secret in secrets:
                text = text.replace(secret, "[REDACTED]")
            text = re.sub(r"(?i)(api_key:\s*)[A-Za-z0-9_-]+", r"\1[REDACTED]", text)
            path.write_text(text, encoding="utf-8")
    corpus.close()
    return result


def reindex(root, manifest, corpus_id="teaching"):
    corpus = Corpus(root, corpus_id)
    try:
        for line in manifest.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            corpus.upsert(record["document_id"], record["title"], record["description"], record["summary"])
        return {"documents": len(corpus.documents()), "fragments": sum(doc["fragment_count"] for doc in corpus.documents())}
    finally:
        corpus.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reindex", type=Path, help="Administrative reconstruction from exported agent-derived L1 records")
    parser.add_argument("--corpus-id", default="teaching", help="Corpus identity for index reconstruction")
    args = parser.parse_args()
    print(json.dumps(reindex(Path.cwd(), args.reindex, args.corpus_id) if args.reindex else export(Path.cwd()), indent=2))
