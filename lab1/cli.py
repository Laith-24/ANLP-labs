"""Interactive CLI. In-memory history survives turns, not process restarts."""
import argparse
import asyncio
from pathlib import Path

from .agent import Organizer


async def run(args):
    async with Organizer(trace_path=args.trace, recursion_limit=args.recursion_limit,
                         turn_timeout=args.turn_timeout) as agent:
        print("File organizer. Paths are relative to workspace. Type /exit to close.")
        print(f"Trace: {agent.trace.path}")
        if not agent.remote:
            print("MCP unavailable: organization works, but indexing cannot succeed.")
        while True:
            try:
                text = await asyncio.to_thread(input, "\nyou> ")
            except (EOFError, KeyboardInterrupt):
                break
            if text.strip().lower() in ("/exit", "exit", "quit"):
                break
            if text.strip():
                print("\nagent> " + await agent.turn(text))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--recursion-limit", type=int, default=80)
    parser.add_argument("--turn-timeout", type=float, default=180)
    parser.add_argument("--new-files", help="Run the actual Lab 1 organizer under the Lab 2/3 ingestion harness for this workspace-relative folder")
    parser.add_argument("--task-id", help="Resume the same ingestion task")
    parser.add_argument("--pause-after-tools", action="store_true")
    parser.add_argument("--corpus-id", default="teaching")
    args = parser.parse_args()
    if args.new_files:
        from .config import load_environment
        from lab3.cli import ingest
        load_environment()
        asyncio.run(ingest(Path.cwd(), args.new_files, args.task_id, args.pause_after_tools, args.corpus_id))
        return
    if not 2 <= args.recursion_limit <= 200 or not 1 <= args.turn_timeout <= 600:
        parser.error("recursion-limit must be 2–200; turn-timeout must be 1–600 seconds")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
