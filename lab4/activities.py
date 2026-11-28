"""Real agent, MCP, Elasticsearch and file operations live in Temporal Activities."""
import asyncio
import os
import json
from contextlib import suppress
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError
from filelock import FileLock

from lab1.agent import Trace
from lab2.state import TaskDB
from lab3.agents import CorpusHarness
from .store import Automation
from .topics import TopicHarness
from .publication import publish


def trace(event, **data):
    info = activity.info()
    Trace(Path.cwd() / "lab4_results" / "activities.jsonl").emit(event, workflow_id=info.workflow_id,
        run_id=info.workflow_run_id, activity=info.activity_type, attempt=info.attempt, process_id=os.getpid(), **data)


@activity.defn
async def prepare_ingestion(request: dict) -> dict:
    task_id = Automation(Path.cwd()).prepare(request["key"], "ingest", request["corpus_id"], request, request.get("limits"))
    trace("prepared", task_id=task_id)
    return {"task_id": task_id}


@activity.defn
async def prepare_topics(request: dict) -> dict:
    task_id = Automation(Path.cwd()).prepare(request["key"], "topics", request["corpus_id"], request, request.get("limits"))
    trace("scope_frozen", task_id=task_id, documents=len(TaskDB(Path.cwd()).get(task_id)["state"]["frozen_documents"]))
    return {"task_id": task_id}


async def agent_run(request, topics=False):
    task_id = request["task_id"]
    db = TaskDB(Path.cwd())
    info = activity.info()
    prior = db.get(task_id)
    trace("agent_start", task_id=task_id, prior_status=prior["status"], prior_usage=prior["usage"])
    async def heartbeat():
        while True:
            activity.heartbeat({"task_id": task_id, "usage": db.get(task_id)["usage"]})
            await asyncio.sleep(2)
    beat = asyncio.create_task(heartbeat())
    try:
        if prior["status"] not in ("completed", "budget_limited", "cancelled"):
            pause = False
            if request.get("hold_after_checkpoint") and info.attempt == 1:
                marker = Path.cwd() / ".automation" / "restart_demo.json"
                with FileLock(str(marker.with_suffix(".lock"))):
                    if not marker.exists():
                        marker.write_text(json.dumps({"workflow_id": request["key"]}))
                    pause = json.loads(marker.read_text())["workflow_id"] == request["key"]
            cls = TopicHarness if topics else CorpusHarness
            result = await cls(Path.cwd(), task_id, pause_after_tools=pause).run()
            if pause and result["status"] == "paused":
                trace("checkpoint_waiting_for_restart", task_id=task_id, usage=result["usage"])
                while True:
                    await asyncio.sleep(1)
            if result["status"] == "failed":
                trace("agent_retryable_failure", task_id=task_id, usage=result["usage"])
                raise ApplicationError("Agent provider/MCP operation failed; durable task retained", type="AgentTransportFailure")
        else:
            result = prior
        trace("agent_end", task_id=task_id, status=result["status"], usage=result["usage"])
        if not topics and result["status"] != "completed":
            raise ApplicationError("Ingestion remains partial; inspect the durable task", non_retryable=True)
        return {"task_id": task_id, "status": result["status"], "usage": result["usage"]}
    finally:
        beat.cancel()
        with suppress(asyncio.CancelledError):
            await beat


@activity.defn
async def run_ingestion(request: dict) -> dict:
    return await agent_run(request)


@activity.defn
async def analyze_topics(request: dict) -> dict:
    return await agent_run(request, topics=True)


@activity.defn
async def publish_topics(request: dict) -> dict:
    record = publish(Path.cwd(), request["corpus_id"], request["key"], request["task_id"])
    trace("report_published", report=record)
    if request.get("fail_after_publish") and activity.info().attempt == 1:
        trace("injected_failure_after_publication", report_id=record["document_id"])
        raise ApplicationError("Demonstration failure after durable publication", type="InjectedPublicationFailure")
    return {key: record[key] for key in ("document_id", "current_path", "status", "covered", "total", "task_id")}
