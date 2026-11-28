"""Measure the unchanged Lab 1 agent on the same long-document request."""
import asyncio
import json
import time
from pathlib import Path

from lab1.agent import Organizer
from lab1.config import PROJECT
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from .meter import input_estimate
from .state import TaskDB


async def main():
    root = Path.cwd()
    db = TaskDB(root)
    task_id = db.workspace.path("lab2_local_verified_task.txt").read_text().strip()
    goal = db.get(task_id)["state"]["goal"]
    output = PROJECT / "examples" / "lab2"
    output.mkdir(parents=True, exist_ok=True)
    trace = output / "baseline_trace.jsonl"
    started = time.monotonic()
    async with Organizer(root=root, trace_path=trace, turn_timeout=90) as agent:
        answer = await agent.turn(goal)
        tokens = sum((m.usage_metadata or {}).get("total_tokens", 0) for m in agent.history if hasattr(m, "usage_metadata"))
        calls = sum(len(m.tool_calls) for m in agent.history if hasattr(m, "tool_calls"))
        corpus = db.workspace.path("lab2_manifest.json")
        expected = list(json.loads(corpus.read_text())["control_facts"].values())
        observed = "\n".join(str(m.content) for m in agent.history)
        retained = [fact for fact in expected if fact in observed]
        verified = set()
        for message in agent.history:
            if isinstance(message, ToolMessage):
                try:
                    result = json.loads(message.content)
                    data = result.get("data") or {}
                    path = data.get("path", "")
                    if path.startswith("data/lab2/"):
                        verified.update(fact for fact in expected if fact in data.get("text", ""))
                    for hit in data.get("hits", []):
                        if hit.get("current_path", "").startswith("data/lab2/"):
                            verified.update(fact for fact in expected if fact in hit.get("text", ""))
                except (TypeError, ValueError, AttributeError):
                    pass
        schemas = [convert_to_openai_tool(t) for t in agent.tools]
        prompt = SystemMessage(content=(PROJECT / "prompts/system.md").read_text())
        peak = max((input_estimate([prompt, *agent.history[:index]], schemas) + 2048
                    for index, message in enumerate(agent.history) if isinstance(message, AIMessage)), default=0)
    result = {"request": goal, "success": len(verified) == 5, "source_verified_facts": len(verified), "tokens": tokens, "tool_calls": calls,
              "peak_context_estimate": peak, "facts_retained": len(retained), "retained_facts": retained,
              "seconds": round(time.monotonic() - started, 3), "answer": answer,
              "limitation": "Unchanged Lab 1 file tools reject inputs over 20 KiB; no selective large-file tools or compaction hooks."}
    (output / "baseline.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
