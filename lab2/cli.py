"""Create, run, inspect and control durable research tasks in the current directory."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from .engine import Harness
from .state import Limits, TaskDB


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("request")
    create.add_argument("--mode", choices=["local", "web"], required=True)
    create.add_argument("--limits", type=Path)
    create.add_argument("--constraint", action="append", default=[])
    for name in ("run", "resume", "status", "pause", "cancel"):
        command = commands.add_parser(name)
        command.add_argument("task_id")
        if name in ("run", "resume"):
            command.add_argument("--pause-after-tools", action="store_true")
    limits = commands.add_parser("raise-limits")
    limits.add_argument("task_id")
    limits.add_argument("--limits", type=Path, required=True)
    resolve = commands.add_parser("resolve-operation")
    resolve.add_argument("task_id")
    resolve.add_argument("key")
    resolve.add_argument("--retry", action="store_true", help="Explicitly permit retry after inspecting effects")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    db = TaskDB(root)
    if args.command == "create":
        config = Limits(**json.loads(args.limits.read_text(encoding="utf-8"))) if args.limits else Limits()
        task_id = db.create(args.request, args.mode, config, args.constraint)
        print(json.dumps({"task_id": task_id, "root": str(root), "status": "queued"}))
    elif args.command in ("run", "resume"):
        result = asyncio.run(Harness(root, args.task_id, args.pause_after_tools).run())
        print(json.dumps({key: result[key] for key in ("id", "status", "usage", "state")}, indent=2, ensure_ascii=False))
    elif args.command == "status":
        print(json.dumps(db.get(args.task_id), indent=2, ensure_ascii=False))
    elif args.command in ("pause", "cancel"):
        db.control(args.task_id, "paused" if args.command == "pause" else "cancelled", "User requested " + args.command)
        print(json.dumps({"task_id": args.task_id, "status": db.get(args.task_id)["status"]}))
    elif args.command == "raise-limits":
        previous = db.get(args.task_id)
        merged = {**previous["limits"], **json.loads(args.limits.read_text(encoding="utf-8"))}
        updated = Limits(**merged)
        for key, value in previous["limits"].items():
            if key in ("tokens", "steps", "tools", "search_calls", "http_requests", "working_context") and getattr(updated, key) < value:
                parser.error("raise-limits does not reduce existing allowances")
        def change(row):
            row["limits"] = updated.model_dump()
            if updated.deadline_seconds > previous["limits"]["deadline_seconds"]:
                row["deadline"] += updated.deadline_seconds - previous["limits"]["deadline_seconds"]
        db.update(args.task_id, change)
        print(json.dumps({"task_id": args.task_id, "limits": updated.model_dump(), "usage_retained": previous["usage"]}))
    elif args.command == "resolve-operation":
        if not db.operation(args.task_id, args.key):
            parser.error("No operation with that key")
        if args.retry:
            with db.connect() as connection:
                connection.execute("DELETE FROM operations WHERE task=? AND key=?", (args.task_id, args.key))
        else:
            db.end_operation(args.task_id, args.key, {"ok": True, "operator_verified": True})
        print(json.dumps({"task_id": args.task_id, "operation": args.key, "resolution": "retry permitted" if args.retry else "effect verified"}))


if __name__ == "__main__":
    main()
