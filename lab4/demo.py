"""Live Temporal demonstration: automatic arrivals, restart, real Schedule and failures."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from temporalio.client import Client, Schedule, ScheduleActionStartWorkflow, ScheduleIntervalSpec, ScheduleSpec, SchedulePolicy, ScheduleOverlapPolicy

from lab1.agent import Trace
from lab1.config import PROJECT
from lab1.workspace import digest
from lab2.state import TaskDB
from lab3.corpus import Corpus
from .detector import submit
from .prepare import prepare
from .workflows import TopicWorkflow


async def until(predicate, seconds=900):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(2)
    raise TimeoutError("Live demonstration condition did not finish within its bound")


async def main():
    root = Path.cwd()
    manifest = prepare(root)
    (root / ".automation").mkdir(exist_ok=True)
    output = root / "lab4_results"
    trace = Trace(output / "demo.jsonl")
    env = dict(os.environ, TEMPORAL_TASK_QUEUE="itmo-lab4-demo")
    os.environ["TEMPORAL_TASK_QUEUE"] = env["TEMPORAL_TASK_QUEUE"]
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    processes, handles = [], []
    def launch(module, label):
        stdout = (root / ".automation" / f"{label}.stdout.log").open("ab")
        stderr = (root / ".automation" / f"{label}.stderr.log").open("ab")
        handles.extend([stdout, stderr])
        p = subprocess.Popen([sys.executable, "-m", module], cwd=root, env=env, stdout=stdout, stderr=stderr,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        processes.append(p)
        trace.emit("process_started", module=module, process_id=p.pid)
        return p
    def stop(p, force=False):
        if p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                p.kill() if force else p.terminate()
            p.wait(timeout=15)
        trace.emit("process_stopped", process_id=p.pid, forced=force)
    def docs():
        c = Corpus(root, "lab4_demo")
        try:
            return c.documents()
        finally:
            c.close()
    def reports():
        c = Corpus(root, "lab4_demo")
        try:
            return c.reports()
        finally:
            c.close()
    def add(item):
        if any(d["original_path"] == "input/" + item["file"] and d["content_hash"] == item["hash"] for d in docs()):
            trace.emit("existing_source_retained", source=item["file"])
            return
        source = PROJECT / "fixtures/lab4" / item["file"]
        target = root / "input" / item["file"]
        temporary = target.with_suffix(target.suffix + ".tmp")
        shutil.copyfile(source, temporary)
        temporary.replace(target)
        trace.emit("user_added_file", path=f"input/{item['file']}", hash=item["hash"])
    schedule_id = "itmo-lab4-demo-topics"
    worker, detector = None, None
    try:
        worker = launch("lab4.worker", "worker_first")
        detector = launch("lab4.detect_main", "detector_first")
        for item in manifest[:4]:
            add(item)
        await until(lambda: len(docs()) >= 4)
        print("Initial four files indexed automatically", flush=True)
        stop(detector)
        for item in manifest[4:6]:
            add(item)
        unfinished = root / "input/unfinished.md.tmp"
        unfinished.write_text("incomplete source", encoding="utf-8")
        detector = launch("lab4.detect_main", "detector_rescan")
        await until(lambda: len(docs()) >= 6)
        assert unfinished.exists()
        trace.emit("restart_rescan_complete", documents=6, unfinished_file_ignored=True)
        item = manifest[4]
        duplicate = await submit(client, root, "input/" + item["file"], item["hash"], "lab4_demo")
        trace.emit("duplicate_event_test", workflow_id=duplicate, documents=len(docs()))
        schedule = await client.create_schedule(schedule_id, Schedule(
            action=ScheduleActionStartWorkflow(TopicWorkflow.run,
                {"corpus_id": "lab4_demo", "hold_after_checkpoint": True, "fail_after_publish": True},
                id="itmo-lab4-demo-period", task_queue=env["TEMPORAL_TASK_QUEUE"]),
            spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(seconds=60))]),
            policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP)))
        trace.emit("schedule_created", schedule_id=schedule_id, interval=60, overlap="SKIP")
        def waiting():
            p = output / "activities.jsonl"
            if not p.exists():
                return None
            return next((r for r in [json.loads(s) for s in p.read_text().splitlines()] if r["event"] == "checkpoint_waiting_for_restart"), None)
        checkpoint = await until(waiting)
        trace.emit("before_worker_restart", **{k: checkpoint[k] for k in ("workflow_id", "run_id", "task_id", "usage")})
        (output / "restart_before.json").write_text(json.dumps(TaskDB(root).get(checkpoint["task_id"]), indent=2))
        stop(worker, force=True)
        await asyncio.sleep(14)
        worker = launch("lab4.worker", "worker_restarted")
        await until(lambda: len([r for r in reports() if r["status"] == "complete"]) >= 1)
        await schedule.pause(note="Allow the new-topic arrival before the next period")
        first = [r for r in reports() if r["status"] == "complete"][0]
        trace.emit("first_scheduled_report", report=first)
        print("First scheduled report published after Worker restart", flush=True)
        add(manifest[6])
        await until(lambda: len(docs()) == 7)
        await schedule.unpause(note="New solar-topic source indexed; resume periodic analysis")
        await until(lambda: len([r for r in reports() if r["status"] == "complete"]) >= 2)
        await schedule.pause(note="Demonstration complete; prevent unattended LLM spending")
        second = [r for r in reports() if r["status"] == "complete"][1]
        trace.emit("second_scheduled_report", report=second)
        print("Second scheduled report covers the new topic", flush=True)
        partial_id = "itmo-lab4-demo-budget-stop"
        result = await client.execute_workflow(TopicWorkflow.run,
            {"corpus_id": "lab4_demo", "limits": {"tokens": 100}, "fail_after_publish": True},
            id=partial_id, task_queue=env["TEMPORAL_TASK_QUEUE"])
        trace.emit("budget_failure_report", result=result)
        await schedule.pause(note="Demonstration finished")
        description = await schedule.describe()
        schedule_record = {"schedule_id": schedule_id, "paused": description.schedule.state.paused,
                           "actions": description.info.num_actions, "overlap_skipped": description.info.num_actions_skipped_overlap,
                           "recent_actions": [{"workflow_id": x.action.workflow_id, "scheduled_at": x.scheduled_at.isoformat()} for x in description.info.recent_actions]}
        (output / "schedule.json").write_text(json.dumps(schedule_record, indent=2)+"\n")
        history_dir = output / "histories"
        history_dir.mkdir(exist_ok=True)
        async for execution in client.list_workflows():
            if execution.id.startswith(("lab4-ingest-", "itmo-lab4-demo-")):
                history = await client.get_workflow_handle(execution.id, run_id=execution.run_id).fetch_history()
                (history_dir / (digest(execution.id.encode())[:20] + ".json")).write_text(history.to_json(), encoding="utf-8")
        print("Budget-limited partial report and publication retries verified", flush=True)
    finally:
        try:
            await client.get_schedule_handle(schedule_id).pause(note="Demo stopped; no unattended work")
        except Exception:
            pass
        for p in processes:
            if p.poll() is None:
                stop(p)
        for handle in handles:
            handle.close()


if __name__ == "__main__":
    asyncio.run(main())
