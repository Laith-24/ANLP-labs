"""Check live Temporal evidence against source bytes, frozen scopes and report history."""
import json
from pathlib import Path

from lab1.workspace import digest
from lab2.state import TaskDB
from lab3.corpus import Corpus


def verify(root):
    output = root / "lab4_results"
    saved = json.loads((output / "verification.json").read_text())
    schedule = json.loads((output / "schedule.json").read_text())
    manifest = json.loads((output / "input_manifest.json").read_text())
    events = [json.loads(line) for line in (output / "activities.jsonl").read_text().splitlines()]
    detector = [json.loads(line) for line in (output / "detector.jsonl").read_text().splitlines()]
    db, corpus = TaskDB(root), Corpus(root, "lab4_demo")
    try:
        docs, reports = corpus.documents(), corpus.reports()
        assert len(docs) == len(manifest) == 7
        by_original = {doc["original_path"]: doc for doc in docs}
        for expected in manifest:
            doc = by_original["input/" + expected["file"]]
            assert doc["content_hash"] == expected["hash"] == digest(corpus.ws.path(doc["current_path"]).read_bytes())
            assert Path(doc["current_path"]).name == expected["file"]
        assert any(event.get("outcome") == "duplicate_rejected" for event in detector)
        assert len([event for event in detector if event["event"] == "detector_start"]) >= 2
        assert corpus.ws.path("input/unfinished.md.tmp").exists()
        complete = [r for r in reports if r["status"] == "complete"]
        assert len(complete) >= 2 and complete[0]["total"] == 6 and complete[1]["total"] == 7
        growth = by_original["input/growth_solar.md"]["document_id"]
        first, second = db.get(complete[0]["task_id"]), db.get(complete[1]["task_id"])
        assert growth not in {d["document_id"] for d in first["state"]["frozen_documents"]}
        assert growth in {d["document_id"] for d in second["state"]["frozen_documents"]}
        growth_groups = [group for group in second["state"]["topics"] if growth in group["document_ids"]]
        assert growth_groups and any(term in json.dumps(growth_groups).lower() for term in ("solar", "photovoltaic", "energy"))
        report_ids = {report["document_id"] for report in reports}
        assert len(report_ids) == len(reports)
        for report in complete:
            task = db.get(report["task_id"])
            assert any(execution["workflow_id"] == report["workflow_id"] and execution["status"] == "COMPLETED"
                       for execution in saved["workflow_executions"])
            scope = {d["document_id"] for d in task["state"]["frozen_documents"]}
            assert not scope & report_ids
            assert scope == set(task["state"]["l1_examined"]) == set(task["state"]["assessments"])
            assert task["status"] == "completed" and report["covered"] == report["total"]
            text = corpus.ws.path(report["current_path"]).read_text(encoding="utf-8")
            import re
            for link in re.findall(r"\]\(([^)]+)\)", text):
                assert (corpus.ws.path(report["current_path"]).parent / link).resolve().is_file()
            for assessment in task["state"]["assessments"].values():
                evidence = assessment["evidence"]
                assert evidence["quote"] in text and evidence["quote"] in corpus.fragment(evidence["fragment_id"])["text"]
        before = json.loads((output / "restart_before.json").read_text())
        starts = [event for event in events if event["event"] == "agent_start" and event["task_id"] == before["id"]]
        resumed = next(event for event in starts if event["attempt"] >= 2)
        assert resumed["prior_usage"] == before["usage"] and before["usage"]["tokens"] > 0
        assert len({event["process_id"] for event in starts}) >= 2
        assert any(r["status"] == "partial" and r["covered"] < r["total"] and r["unread"] for r in reports)
        publications = [event for event in events if event["event"] == "report_published"]
        assert any(event["attempt"] == 2 for event in publications)
        for workflow_id in {event["workflow_id"] for event in publications}:
            assert len({event["report"]["document_id"] for event in publications if event["workflow_id"] == workflow_id}) == 1
        assert schedule["paused"] and schedule["actions"] >= 2
        if (output / "merged_schedule.json").exists():
            assert json.loads((output / "merged_schedule.json").read_text())["paused"]
        actual_scheduled = {item["workflow_id"] for item in schedule["recent_actions"]}
        assert complete[0]["workflow_id"] in actual_scheduled and complete[1]["workflow_id"] in actual_scheduled
        l0 = json.loads((output / "l0.json").read_text())
        assert l0["latest_report"] == reports[-1]["document_id"] and len(l0["reports"]) == len(reports)
        assert saved["source_and_index_integrity"] and saved["report_opened_from_l0"]
        assert any(any(len(group["document_ids"]) > 1 for group in db.get(report["task_id"])["state"].get("topics", [])) for report in complete)
        result = {"passed": True, "source_documents": 7, "l2_fragments": saved["l2_fragments"],
                  "complete_scheduled_reports": len(complete), "first_scope": 6, "second_scope": 7,
                  "partial_reports": sum(r["status"] == "partial" for r in reports),
                  "worker_restart_retained_task_and_usage": True, "publication_retry_no_duplicates": True,
                  "generated_reports_excluded": True, "new_topic_in_next_period": True,
                  "automatic_ingestion": True, "l0_report_navigation": True, "schedule_paused_after_demo": True}
        result["related_source_topics_merged"] = True
        (output / "demonstration_checks.json").write_text(json.dumps(result, indent=2)+"\n")
        return result
    finally:
        corpus.close()


if __name__ == "__main__":
    print(json.dumps(verify(Path.cwd()), indent=2))
