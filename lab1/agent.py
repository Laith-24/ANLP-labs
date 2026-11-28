"""Prebuilt LangGraph ReAct runtime; no custom nodes, edges or ReAct loop."""
import asyncio
import json
import os
import re
import sys
import uuid
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from pathlib import Path

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent

from .config import PROJECT, model_settings, workspace_root
from .tools import make_tools
from .workspace import Workspace, fail


class Trace:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.secrets = [value for name, value in os.environ.items()
                        if any(part in name.upper() for part in ("KEY", "TOKEN", "PASSWORD")) and len(value) >= 6]

    def emit(self, event: str, **data):
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, **data}
        text = json.dumps(record, ensure_ascii=False, default=str)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"(?i)(api_key:\s*)[A-Za-z0-9_-]+", r"\1[REDACTED]", text)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def unpack_mcp(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        return json.loads(value)
    for block in value:
        if isinstance(block, dict) and block.get("type") == "text":
            return json.loads(block["text"])
    raise ValueError("MCP response did not contain a JSON result.")


class Organizer:
    def __init__(self, trace_path: Path | None = None, root: Path | None = None,
                 recursion_limit: int = 80, turn_timeout: float = 180, incoming_roots=None, allow_large_moves=False):
        self.workspace = Workspace(root or workspace_root(), incoming_roots=incoming_roots, allow_large_moves=allow_large_moves)
        self.session_id = str(uuid.uuid4())
        self.trace = Trace(trace_path or PROJECT / "traces" / f"session_{self.session_id}.jsonl")
        self.history = []
        self.recursion_limit = recursion_limit
        self.turn_timeout = turn_timeout
        self.stack = AsyncExitStack()

    async def __aenter__(self):
        settings = model_settings()
        # Load env before refreshing the redaction list.
        self.trace = Trace(self.trace.path)
        env = dict(os.environ)
        env["WORKSPACE_ROOT"] = str(self.workspace.root)
        self.client = MultiServerMCPClient({"elastic": {"transport": "stdio", "command": sys.executable,
                                                       "args": ["-m", "lab1.mcp_server"], "cwd": str(PROJECT), "env": env}})
        self.remote = {}
        try:
            self.mcp_session = await self.stack.enter_async_context(self.client.session("elastic"))
            discovered = await load_mcp_tools(self.mcp_session)
            for remote in discovered:
                async def call(_remote=remote, **kwargs):
                    try:
                        return unpack_mcp(await asyncio.wait_for(_remote.ainvoke(kwargs), timeout=40))
                    except Exception:
                        return fail(ValueError("MCP transport unavailable or timed out; retry when the server is ready."))
                self.remote[remote.name] = StructuredTool.from_function(
                    coroutine=call, name=remote.name, description=remote.description,
                    args_schema=remote.args_schema,
                    handle_validation_error=lambda exc: fail(ValueError("Invalid MCP arguments.")))
        except Exception:
            self.trace.emit("mcp_unavailable", session_id=self.session_id)

        async def sync_index(document_id):
            tool = self.remote.get("sync_document")
            if tool is None:
                raise ValueError("MCP unavailable.")
            result = await tool.ainvoke({"document_id": document_id})
            if not result.get("ok"):
                raise ValueError("MCP synchronization failed.")
            self.trace.emit("mcp_path_sync", document_id=document_id, result=result)
            return result

        model = ChatOpenAI(**settings, temperature=0, max_tokens=2048, timeout=45, max_retries=1,
                           http_async_client=httpx.AsyncClient(trust_env=False),
                           extra_body={"chat_template_kwargs": {"enable_thinking": False}})
        self.model = model
        self.tools = make_tools(self.workspace, sync_index) + list(self.remote.values())
        self.graph = create_react_agent(model=model, tools=self.tools,
                                       prompt=(PROJECT / "prompts" / "system.md").read_text(encoding="utf-8"), version="v1")
        self.trace.emit("session_start", session_id=self.session_id, model=settings["model"],
                        tools=[tool.name for tool in self.tools], graph=self.graph.get_graph().draw_mermaid())
        return self

    async def __aexit__(self, *args):
        self.trace.emit("session_end", session_id=self.session_id)
        await self.stack.aclose()
        await self.model.http_async_client.aclose()

    async def turn(self, text: str) -> str:
        run_id = str(uuid.uuid4())
        self.history.append(HumanMessage(content=text))
        self.trace.emit("user", session_id=self.session_id, run_id=run_id, content=text)
        try:
            async with asyncio.timeout(self.turn_timeout):
                async for mode, payload in self.graph.astream(
                    {"messages": self.history}, config={"recursion_limit": self.recursion_limit, "run_id": run_id},
                    stream_mode=["updates", "values"]):
                    if mode == "values":
                        # Replace with the full library state; never append the full history twice.
                        self.history = payload["messages"]
                    else:
                        for node, update in payload.items():
                            if update:
                                messages = update.get("messages", [])
                                self.trace.emit("graph_node", run_id=run_id, node=node,
                                                messages=[m.model_dump(mode="json") for m in messages])
            answer = self.history[-1].content
            if not isinstance(answer, str):
                answer = json.dumps(answer, ensure_ascii=False)
        except Exception as exc:
            # A limit can interrupt between model tool calls and their results.
            # Complete those pairs before accepting another user turn.
            calls = {call["id"]: call for m in self.history if isinstance(m, AIMessage) for call in m.tool_calls}
            answered = {m.tool_call_id for m in self.history if isinstance(m, ToolMessage)}
            for call_id in calls.keys() - answered:
                self.history.append(ToolMessage(content=json.dumps(fail(ValueError("Turn stopped before tool completion; inspect current state before retry."))), tool_call_id=call_id))
            answer = f"Turn stopped ({type(exc).__name__}). Completed file operations remain saved; inspect current state before retrying."
            self.history.append(AIMessage(content=answer))
            self.trace.emit("turn_error", run_id=run_id, error_type=type(exc).__name__, detail=str(exc))
        self.trace.emit("answer", run_id=run_id, content=answer, history_messages=len(self.history))
        return answer
