"""Start detection, manage a real Temporal Schedule and inspect L0 reports."""
import argparse
import asyncio
import json
import os
import uuid
from datetime import timedelta
from pathlib import Path

from temporalio.client import Client, Schedule, ScheduleActionStartWorkflow, ScheduleIntervalSpec, ScheduleSpec, SchedulePolicy, ScheduleOverlapPolicy, ScheduleState

from lab3.corpus import Corpus
from lab3.rpc import CorpusRPC
from .detector import watch
from .workflows import TopicWorkflow
from .store import Automation


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-id", default="lab4_demo")
    commands = parser.add_subparsers(dest="command", required=True)
    detect = commands.add_parser("detect")
    detect.add_argument("--poll", type=float, default=1)
    detect.add_argument("--stable-seconds", type=float, default=2)
    detect.add_argument("--once", action="store_true")
    schedule = commands.add_parser("schedule-create")
    schedule.add_argument("--id", default="itmo-lab4-topics")
    schedule.add_argument("--interval", type=int, default=180)
    schedule.add_argument("--max-topics", type=int, default=5)
    schedule.add_argument("--hold-after-checkpoint", action="store_true", help="Demonstration: first Activity attempt waits at a durable tool checkpoint")
    schedule.add_argument("--fail-after-publish", action="store_true", help="Demonstration: first publication attempt fails after committing its immutable report")
    for name in ("schedule-pause", "schedule-resume", "schedule-status", "schedule-delete"):
        command = commands.add_parser(name)
        command.add_argument("--id", default="itmo-lab4-topics")
    status = commands.add_parser("status")
    status.add_argument("workflow_id")
    commands.add_parser("reports")
    commands.add_parser("retry-failed-ingestion", help="Explicitly reset failed ingestion workflows after correcting their external failure")
    read = commands.add_parser("read-report")
    read.add_argument("document_id")
    args = parser.parse_args()
    root = Path.cwd()
    if args.command == "detect":
        await watch(root, args.corpus_id, args.poll, args.stable_seconds, args.once)
        return
    if args.command in ("reports", "read-report"):
        rpc = await CorpusRPC(root, args.corpus_id).open()
        try:
            if args.command == "reports":
                cursor, rows = None, []
                while True:
                    page = await rpc.call("list_reports", cursor=cursor)
                    rows += page["items"]
                    cursor = page["next_cursor"]
                    if not cursor:
                        break
                print(json.dumps(rows, indent=2))
            else:
                offset = 0
                while True:
                    page = await rpc.call("read_report", document_id=args.document_id, offset=offset)
                    print(page["text"], end="")
                    offset = page["next_offset"]
                    if offset is None:
                        break
        finally:
            await rpc.close()
        return
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    if args.command == "retry-failed-ingestion":
        from temporalio.api.workflowservice.v1 import ResetWorkflowExecutionRequest
        from temporalio.api.common.v1 import WorkflowExecution
        from lab1.agent import Trace
        store = Automation(root)
        with store.connect() as db:
            rows = db.execute("SELECT workflow FROM arrivals").fetchall()
        for row in rows:
            handle = client.get_workflow_handle(row[0])
            description = await handle.describe()
            if description.status.name != "FAILED":
                continue
            history = await handle.fetch_history()
            event = next(e for e in history.events if e.HasField("workflow_task_completed_event_attributes"))
            reset = await client.workflow_service.reset_workflow_execution(ResetWorkflowExecutionRequest(
                namespace=client.namespace, workflow_execution=WorkflowExecution(workflow_id=description.id, run_id=description.run_id),
                workflow_task_finish_event_id=event.event_id, request_id=str(uuid.uuid4()),
                reason="Explicit retry after external failure was corrected; retain stable harness task"))
            Trace(store.ws.path("lab4_results/recovery.jsonl")).emit("workflow_reset", workflow_id=description.id,
                previous_run_id=description.run_id, new_run_id=reset.run_id, task_id=store.task(description.id))
            print(json.dumps({"workflow_id": description.id, "new_run_id": reset.run_id}))
    elif args.command == "schedule-create":
        if args.interval < 10:
            parser.error("Use an interval of at least ten seconds")
        handle = await client.create_schedule(args.id, Schedule(
            action=ScheduleActionStartWorkflow(TopicWorkflow.run,
                {"corpus_id": args.corpus_id, "hold_after_checkpoint": args.hold_after_checkpoint,
                 "fail_after_publish": args.fail_after_publish, "max_topics": args.max_topics}, id=args.id + "-run", task_queue=os.getenv("TEMPORAL_TASK_QUEUE", "itmo-lab4")),
            spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(seconds=args.interval))]),
            policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP), state=ScheduleState(note="Whole-corpus topic reports; skip overlaps")))
        print(json.dumps({"schedule_id": handle.id, "interval_seconds": args.interval, "overlap": "SKIP"}))
    elif args.command == "status":
        h = client.get_workflow_handle(args.workflow_id)
        d = await h.describe()
        print(json.dumps({"workflow_id": d.id, "run_id": d.run_id, "status": d.status.name}, indent=2))
    else:
        handle = client.get_schedule_handle(args.id)
        if args.command == "schedule-pause":
            await handle.pause(note="Paused explicitly")
        elif args.command == "schedule-resume":
            await handle.unpause(note="Resumed explicitly")
        elif args.command == "schedule-delete":
            await handle.delete()
        else:
            d = await handle.describe()
            print(json.dumps({"schedule_id": args.id, "paused": d.schedule.state.paused, "actions": d.info.num_actions,
                              "overlap_skipped": d.info.num_actions_skipped_overlap,
                              "recent_actions": [{"workflow_id": r.action.workflow_id, "scheduled_at": r.scheduled_at.isoformat()} for r in d.info.recent_actions]}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
