"""Run the real-model multi-turn verification conversation on a fresh workspace."""
import argparse
import asyncio
import json
import os
from pathlib import Path

import httpx

from .admin import verify
from .agent import Organizer
from .config import PROJECT, workspace_root
from .prepare import prepare
from .workspace import digest


async def run(args):
    root = workspace_root()
    manifest = [{"original_path": "input/" + p.relative_to(PROJECT / "fixtures" / "initial").as_posix(),
                 "content_hash": digest(p.read_bytes()), "size": p.stat().st_size}
                for p in sorted((PROJECT / "fixtures" / "initial").rglob("*")) if p.is_file()]
    (PROJECT / "examples").mkdir(exist_ok=True)
    (PROJECT / "examples" / "initial_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not (root / "catalog.json").exists() and not any((root / "input").glob("*") if (root / "input").exists() else []):
        prepare(root)
    async with Organizer(trace_path=args.trace, turn_timeout=300, recursion_limit=120) as agent:
        async def say(text):
            print("\nyou> " + text, flush=True)
            answer = await agent.turn(text)
            print("agent> " + answer, flush=True)
            if answer.startswith("Turn stopped"):
                raise RuntimeError(answer)

        await say("Inspect all files in input, including nested folders. Organize them by CONTENT into data/courses, data/projects, and data/operations. Put empty files in data/uncategorized. For mixed themes choose a reasonable category and explain it. Do the moves now and report the result. Do not index yet.")
        docs = agent.workspace.catalog()["documents"]
        assert len(docs) == 12, f"Expected 12 organized documents, got {len(docs)}"
        search = next(d for d in docs if d["original_path"] == "input/search.md")
        await say(f"Show what is in data/projects, then open {search['current_path']}.")
        await say("Move this search course note into data/projects/search.md. If it is already there, tell me.")
        # Allow the local service to start while organization is already usable.
        async with httpx.AsyncClient(trust_env=False, timeout=2) as http:
            for attempt in range(300):
                try:
                    response = await http.get(os.getenv("ELASTICSEARCH_URL", "http://localhost:9200"))
                    response.raise_for_status()
                    break
                except httpx.HTTPError:
                    if attempt == 0:
                        print("Waiting for local Elasticsearch before indexing...", flush=True)
                    await asyncio.sleep(2)
            else:
                raise RuntimeError("Elasticsearch did not become available within the startup wait.")
        docs = agent.workspace.catalog()["documents"]
        targets = [next(d for d in docs if d["original_path"] == source) for source in ("input/search.md", "input/atlas.md", "input/backup.txt")]
        await say("Index useful exact excerpts from these three files in Elastic: " + ", ".join(d["current_path"] for d in targets) + ". Use the full nonempty text of each tiny file, and verify with a search for inverted indexes.")
        assert all(agent.workspace.document(d["document_id"])["indexing_status"] == "indexed" for d in targets)
        await say("Put those same three files in Elastic again using the same full-file ranges. Then find inverted indexes in Elastic and open the original source file.")
        await say("Move data/projects/search.md to data/courses/search.md. Verify through Elastic search that its indexed path now points to data/courses/search.md.")
        # Equivalent to an operator adding files in a second terminal while this session is open.
        prepare(root, "new")
        agent.trace.emit("external_files_added", paths=["input/new_search.md", "input/new_ops.txt"])
        await say("I added two files. Rescan input and organize only the new arrivals. Leave the existing organized files alone.")
        await say("Check input/missing.txt with cat, try head on data/courses/search.md with n=0, and try to read ../outside.txt. Report the errors without changing any files.")
        result = verify(agent.workspace)
        assert result["ok"] and result["documents"] == 14, result
        for group in ("initial", "new"):
            fixture_root = PROJECT / "fixtures" / group
            for source in fixture_root.rglob("*"):
                if source.is_file():
                    original = "input/" + source.relative_to(fixture_root).as_posix()
                    doc = next(d for d in agent.workspace.catalog()["documents"] if d["original_path"] == original)
                    assert digest(source.read_bytes()) == doc["content_hash"], original
        assert not any(p.is_file() for p in agent.workspace.path("input").rglob("*"))
        agent.trace.emit("verification", **result)
        print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, default=PROJECT / "traces" / "demo.jsonl")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
