"""Export selected technical task evidence inside the task root."""
import json
import argparse
import shutil
from pathlib import Path

from lab1.config import PROJECT
from .state import TaskDB


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", help="Local task ID; defaults to the submitted demo pointer")
    parser.add_argument("--web", help="Web task ID; defaults to the submitted demo pointer")
    args = parser.parse_args()
    db = TaskDB(Path.cwd())
    output = db.workspace.path("lab2_results")
    output.mkdir(exist_ok=True)
    results = {}
    expected = list(json.loads(db.workspace.path("lab2_manifest.json").read_text())["control_facts"].values())
    for label, filename in (("local", "lab2_local_verified_task.txt"), ("web", "lab2_web_verified_complete_task.txt")):
        task_id = getattr(args, label) or db.workspace.path(filename).read_text().strip()
        task = db.get(task_id)
        trace = db.workspace.path(f".harness/traces/{task_id}.jsonl")
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        reservations = [e for e in events if e["event"] == "llm_reserved"]
        assert all(e["input_estimate"] + e["output_reservation"] <= e["working_window"] <= e["actual_window"] for e in reservations)
        peak = max((e["input_estimate"] + e["output_reservation"] for e in reservations), default=0)
        report = task["state"].get("report")
        if report:
            (output / f"{label}_overview.md").write_text(db.read_artifact(report["artifact_id"]), encoding="utf-8")
        snapshot = {key: task[key] for key in ("id", "status", "limits", "usage", "state")}
        (output / f"{label}_state.json").write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
        shutil.copyfile(trace, output / f"{label}_trace.jsonl")
        quotes = [e["quote"] for e in task["state"]["evidence"]]
        results[label] = {"task_id": task_id, "status": task["status"], "usage": task["usage"],
                          "peak_context_estimate": peak, "compactions": task["state"]["compactions"],
                          "verified_control_facts": sum(fact in quotes for fact in expected),
                          "evidence": len(quotes), "queries": len(task["state"]["queries"]),
                          "discovered": len(task["state"]["queue"]),
                          "read_sources": len({v.get("final_url", v["url"]) for v in task["state"]["queue"].values() if v["status"] == "done"}),
                          "process_ids": list(dict.fromkeys(e["process_id"] for e in events if e["event"] == "run_start")),
                          "seconds": round(sum(e["seconds"] for e in events if e["event"] == "task_stopped"), 3)}
    baseline_path = PROJECT / "examples/lab2/baseline.json"
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text())
        # The manifest is an answer key, not independent source verification.
        # Inspect the final isolated baseline trace for actual source-read results.
        events = [json.loads(line) for line in (PROJECT / "examples/lab2/baseline_trace.jsonl").read_text().splitlines()]
        start = max(i for i, event in enumerate(events) if event["event"] == "session_start")
        verified = set()
        for event in events[start:]:
            if event["event"] == "graph_node":
                for message in event["messages"]:
                    if message.get("type") == "tool":
                        try:
                            data = (json.loads(message["content"]).get("data") or {})
                            if data.get("path", "").startswith("data/lab2/"):
                                verified.update(fact for fact in expected if fact in data.get("text", ""))
                            for hit in data.get("hits", []):
                                if hit.get("current_path", "").startswith("data/lab2/"):
                                    verified.update(fact for fact in expected if fact in hit.get("text", ""))
                        except (ValueError, TypeError, AttributeError):
                            pass
        baseline.update(source_verified_facts=len(verified), success=len(verified) == 5,
                        fact_retention_note="Manifest facts may be retained without independently verifying their source passages.")
        baseline_path.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
        (output / "baseline.json").write_text(json.dumps(baseline, indent=2) + "\n")
        results["baseline"] = {key: baseline.get(key) for key in ("success", "tokens", "tool_calls", "seconds", "peak_context_estimate", "facts_retained", "source_verified_facts")}
    earlier = db.workspace.path("lab2_web_complete_task.txt")
    if earlier.exists():
        partial_id = earlier.read_text().strip()
        partial = db.get(partial_id)
        partial_trace = db.workspace.path(f".harness/traces/{partial_id}.jsonl")
        shutil.copyfile(partial_trace, output / "budget_recovery_trace.jsonl")
        results["partial_research_run"] = {"task_id": partial_id, "status": partial["status"], "usage": partial["usage"],
                                           "reason": partial["state"]["reason"],
                                           "note": "Budget stops/limit raises and unsuccessful source validation retained as partial evidence; not a completed task."}
    (output / "verification.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
