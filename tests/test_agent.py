import json
import uuid

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI

import lab1.agent as module


class LoopModel(ChatOpenAI):
    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content="", tool_calls=[{"name": "ls", "args": {"path": "input"}, "id": uuid.uuid4().hex, "type": "tool_call"}]))])


async def test_graph_limit_and_valid_history_on_followup(tmp_path, monkeypatch, request):
    monkeypatch.setattr(module, "ChatOpenAI", LoopModel)
    monkeypatch.setenv("LLM_API_KEY", "test-local-only")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1/v1")
    async with module.Organizer(root=tmp_path / "workspace", trace_path=tmp_path / "trace.jsonl", recursion_limit=4) as agent:
        answer = await agent.turn("List input repeatedly.")
        assert "Turn stopped" in answer or "more steps" in answer
        await agent.turn("What remains?")
        users = [m.content for m in agent.history if isinstance(m, HumanMessage)]
        assert users == ["List input repeatedly.", "What remains?"]
        calls = [c["id"] for m in agent.history if isinstance(m, AIMessage) for c in m.tool_calls]
        results = [m.tool_call_id for m in agent.history if isinstance(m, ToolMessage)]
        assert sorted(calls) == sorted(results)
        assert len(calls) == len(set(calls))
    records = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    nodes = [r["node"] for r in records if r["event"] == "graph_node"]
    assert nodes[:3] == ["agent", "tools", "agent"]
    assert any(r["event"] == "turn_error" for r in records) or "more steps" in answer
    destination = request.config.getoption("--evidence-dir")
    if destination:
        from pathlib import Path
        folder = Path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "graph_limit.jsonl").write_text((tmp_path / "trace.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
