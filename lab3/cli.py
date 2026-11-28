"""Corpus setup, actual Lab 1 ingestion, conversation and durable child control."""
import argparse
import asyncio
import json
import uuid
from pathlib import Path

from lab1.workspace import digest
from lab2.state import Limits, TaskDB
from .agents import CorpusHarness
from .corpus import Corpus
from .embeddings import Embeddings
from .scans import Scans


def limits_for(role, overrides=None):
    values = dict(tokens=800000, steps=300, tools=600, working_context=32000,
                  output_tokens=1800, tool_chars=4000, step_chars=16000, deadline_seconds=3600)
    if role == "main":
        values.update(tokens=1500000, steps=500, tools=1000)
    values.update(overrides or {})
    return Limits(**values)


async def ingest(root, folder, task_id=None, pause_after_tools=False, corpus_id="teaching", limits=None):
    db = TaskDB(root)
    source_folder = db.workspace.path(folder)
    if not source_folder.is_dir() or source_folder == db.root or any(source_folder.is_relative_to(db.workspace.path(folder)) for folder in ("data", ".harness", ".corpus")):
        raise ValueError("Choose an existing allowed incoming folder, not data or harness state.")
    normalized = db.workspace.relative(source_folder)
    if task_id is None:
        inputs = []
        for path in sorted(source_folder.rglob("*")):
            relative = db.workspace.relative(path)
            resolved = db.workspace.path(relative)
            if resolved.is_file() and path.suffix.lower() in (".md", ".txt"):
                if resolved.stat().st_size > 8 * 1024 * 1024:
                    raise ValueError("Incoming source exceeds the 8 MiB ingestion limit.")
                inputs.append({"source": relative, "hash": digest(resolved.read_bytes())})
        request = f"Inspect and organize the allowed incoming folder {normalized}. Derive document summaries and folders from contents, move files into data/lab3 and index all text into L0/L1/L2 through MCP. Preserve IDs and bytes."
        task_id = db.create(request, "ingest", limits or limits_for("ingest"))
        db.state(task_id, role="ingest", corpus_id=corpus_id, incoming_folder=normalized,
                 ingestion_inputs=inputs, ingested={}, inspected=[], children=[])
    else:
        state = db.get(task_id)["state"]
        if state["role"] != "ingest" or state["incoming_folder"] != normalized:
            raise ValueError("Task/folder do not match the persisted ingestion contract.")
    print(json.dumps({"task_id": task_id, "incoming_folder": normalized}), flush=True)
    result = await CorpusHarness(root, task_id, pause_after_tools).run()
    print(json.dumps({"task_id": task_id, "status": result["status"], "usage": result["usage"],
                      "ingested": len(result["state"].get("ingested", {})), "reason": result["state"]["reason"]}), flush=True)
    return result


async def ask(root, question, task_id=None, corpus_id="teaching"):
    db = TaskDB(root)
    if task_id is None:
        task_id = db.create(question, "main", limits_for("main"))
        db.state(task_id, role="main", corpus_id=corpus_id, children=[])
    state = db.get(task_id)["state"]
    if state.get("role") != "main":
        raise ValueError("Conversation ID is not a main-agent task.")
    db.state(task_id, latest_request=question, user_turn_id="user_" + uuid.uuid4().hex,
             read_fragments_current={}, open_questions=[])
    result = await CorpusHarness(root, task_id).run()
    answer = result["state"].get("answer") if result["state"].get("answer_turn") == result["state"].get("user_turn_id") else result["state"]["reason"]
    print(json.dumps({"conversation_id": task_id, "status": result["status"], "answer": answer, "usage": result["usage"]}, ensure_ascii=False), flush=True)
    return result


async def chat(root, task_id=None, corpus_id="teaching"):
    print("Corpus chat. /exit closes; the conversation ID resumes in another process.")
    while True:
        try:
            question = await asyncio.to_thread(input, "\nyou> ")
        except (EOFError, KeyboardInterrupt):
            return
        if question.strip().lower() in ("/exit", "exit", "quit"):
            return
        if question.strip():
            result = await ask(root, question, task_id, corpus_id)
            task_id = result["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare-embeddings")
    sub.add_parser("prepare-data")
    for name in ("ingest", "ask", "chat", "scan", "resume", "status", "pause", "cancel"):
        command = sub.add_parser(name)
        command.add_argument("--corpus-id", default="teaching")
        if name in ("ingest", "ask", "chat"):
            command.add_argument("--task-id")
        if name == "ingest":
            command.add_argument("--new-files", required=True)
            command.add_argument("--pause-after-tools", action="store_true")
        if name == "ask":
            command.add_argument("question")
        if name == "scan":
            command.add_argument("assignment")
            command.add_argument("--folder", required=True)
            command.add_argument("--limits", type=Path)
        if name in ("resume", "status", "pause", "cancel"):
            command.add_argument("task_id")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    db = TaskDB(root)
    if args.command == "prepare-embeddings":
        Embeddings(root, download=True)
        print(db.workspace.path(".corpus/embedding_lock.json").read_text())
    elif args.command == "prepare-data":
        from .prepare import prepare
        print(json.dumps(prepare(root)))
    elif args.command == "ingest":
        asyncio.run(ingest(root, args.new_files, args.task_id, args.pause_after_tools, args.corpus_id))
    elif args.command == "ask":
        asyncio.run(ask(root, args.question, args.task_id, args.corpus_id))
    elif args.command == "chat":
        asyncio.run(chat(root, args.task_id, args.corpus_id))
    elif args.command == "scan":
        override = json.loads(args.limits.read_text()) if args.limits else {}
        task_id = db.create(args.assignment, "exhaustive", limits_for("exhaustive", override))
        db.state(task_id, role="exhaustive", corpus_id=args.corpus_id, scope_folder=args.folder, children=[])
        corpus = Corpus(root, args.corpus_id)
        try:
            Scans(corpus).freeze(task_id, args.assignment, args.folder)
        finally:
            corpus.close()
        print(json.dumps({"task_id": task_id}), flush=True)
        result = asyncio.run(CorpusHarness(root, task_id).run())
        print(json.dumps({"task_id": task_id, "status": result["status"], "usage": result["usage"], "reason": result["state"]["reason"]}))
    elif args.command == "resume":
        result = asyncio.run(CorpusHarness(root, args.task_id).run())
        response = {"task_id": result["id"], "status": result["status"], "usage": result["usage"], "reason": result["state"]["reason"]}
        if result["state"].get("role") == "main":
            response["answer"] = result["state"].get("answer") if result["state"].get("answer_turn") == result["state"].get("user_turn_id") else result["state"]["reason"]
        print(json.dumps(response))
    elif args.command == "status":
        result = db.get(args.task_id)
        if result["state"].get("role") == "exhaustive":
            corpus = Corpus(root, result["state"].get("corpus_id", "teaching"))
            try:
                result["coverage"] = Scans(corpus).status(args.task_id)
            finally:
                corpus.close()
        print(json.dumps(result, indent=2))
    else:
        db.control(args.task_id, "paused" if args.command == "pause" else "cancelled", "User requested " + args.command)
        print(json.dumps({"task_id": args.task_id, "status": db.get(args.task_id)["status"]}))


if __name__ == "__main__":
    main()
