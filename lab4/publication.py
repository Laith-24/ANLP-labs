"""Idempotent immutable report files, catalog entries and L0 latest/history pointers."""
import json
import uuid
from pathlib import PurePosixPath

from lab1.workspace import digest
from lab2.state import TaskDB
from lab3.corpus import Corpus


def publish(root, corpus_id, key, task_id):
    corpus, tasks = Corpus(root, corpus_id), TaskDB(root)
    try:
        with corpus.lock:
            report_id = str(uuid.uuid5(uuid.NAMESPACE_URL, corpus_id + ":topics:" + key))
            previous = next((r for r in corpus.reports() if r["document_id"] == report_id), None)
            if previous:
                corpus.read_report(report_id)
                corpus.write_l0()
                return previous
            task = tasks.get(task_id)
            state = task["state"]
            scope, assessments = state["frozen_documents"], state["assessments"]
            complete = task["status"] == "completed" and set(assessments) == {d["document_id"] for d in scope} and bool(state["report"])
            status = "complete" if complete else "partial"
            missing = [doc for doc in scope if doc["document_id"] not in assessments]
            groups = state.get("topics") or [{"title": "Unmerged partial assessments", "description": "Analysis stopped before every document could be assessed and merged.", "document_ids": list(assessments)}]
            title = f"Corpus topics — {state['period']} — {status}"
            lines = [f"# {title}", "", f"Period/run start (UTC): {state['period']}",
                     f"Workflow: `{key}`", f"Harness task: `{task_id}`", f"Status: **{status.upper()}**", "",
                     f"Coverage: {len(assessments)}/{len(scope)} frozen source documents assessed; {len(state['l1_examined'])}/{len(scope)} L1 structures examined.",
                     "Generated topic reports are excluded from the analysis input. Files arriving after this scope was frozen enter the next period.", ""]
            for group in groups:
                lines += [f"## {group['title']}", group["description"], ""]
                for document_id in group["document_ids"]:
                    doc = next(d for d in scope if d["document_id"] == document_id)
                    evidence = assessments[document_id]["evidence"]
                    fragment = corpus.fragment(evidence["fragment_id"])
                    assert evidence["quote"] in fragment["text"] and fragment["content_hash"] == doc["content_hash"]
                    link = "../" + PurePosixPath(doc["current_path"]).relative_to("data").as_posix()
                    lines += [f"- [{doc['title']}]({link}) — document_id `{document_id}`; source `{doc['current_path']}`; lines {evidence['start_line']}–{evidence['end_line']}; fragment_id `{evidence['fragment_id']}`.",
                              f"  > {evidence['quote']}", ""]
            lines += ["## Scope and omissions", ""]
            lines += [f"- `{doc['document_id']}` — `{doc['current_path']}` — {'assessed' if doc['document_id'] in assessments else 'UNREAD'} — SHA-256 `{doc['content_hash']}`" for doc in scope]
            lines += ["", f"Unread documents: {len(missing)}.", f"Harness stop reason: {state['reason'] or 'none'}."]
            if not complete:
                lines += ["", "This report is PARTIAL. Omitted source material has not been verified; absence of a topic is not evidence of its absence from the corpus."]
            if state["errors"]:
                lines += ["", f"Recorded harness errors: {len(state['errors'])}; see the task trace for sanitized details."]
            text = "\n".join(lines) + "\n"
            path = f"data/_reports/topics_{report_id}.md"
            raw = text.encode("utf-8")
            destination = corpus.ws.path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                if destination.read_bytes() != raw:
                    raise ValueError("Existing immutable report differs; refusing overwrite")
            else:
                temporary = destination.with_suffix(".md.tmp")
                temporary.write_bytes(raw)
                temporary.replace(destination)
            record = {"document_id": report_id, "kind": "topic_report", "workflow_id": key,
                      "task_id": task_id, "current_path": path, "title": title, "content_hash": digest(raw),
                      "period": state["period"], "status": status, "covered": len(assessments), "total": len(scope),
                      "unread": [d["document_id"] for d in missing], "read_more": "read_report(document_id, offset, length)"}
            with corpus.ws.lock:
                catalog = corpus.ws.catalog()
                if not any(d["document_id"] == report_id for d in catalog["documents"]):
                    catalog["documents"].append({**record, "original_path": path, "category": "data/_reports",
                                                 "indexing_status": "not_indexed", "excerpt_ids": []})
                    corpus.ws.save_catalog(catalog)
            with corpus.connect() as db:
                db.execute("INSERT INTO corpus_reports VALUES(?,?,?,?)", (report_id, corpus_id, state["period"], json.dumps(record)))
            corpus.write_l0()
            return record
    finally:
        corpus.close()
