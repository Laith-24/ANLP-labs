"""Persistent MCP adapter shared by ingestion, main and specialized agents."""
import asyncio
import os
import sys
from contextlib import AsyncExitStack

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from lab1.agent import unpack_mcp
from lab1.config import PROJECT


class CorpusRPC:
    def __init__(self, root, corpus_id="teaching", trace=None):
        self.root, self.corpus_id, self.trace = root, corpus_id, trace
        self.stack = AsyncExitStack()
        self.tools = {}

    async def open(self, external_stack=None):
        env = dict(os.environ, WORKSPACE_ROOT=str(self.root), LAB3_CORPUS_ID=self.corpus_id)
        client = MultiServerMCPClient({"corpus": {"transport": "stdio", "command": sys.executable,
                                                 "args": ["-m", "lab3.mcp_server"], "cwd": str(PROJECT), "env": env}})
        self.session = await (external_stack or self.stack).enter_async_context(client.session("corpus"))
        self.tools = {tool.name: tool for tool in await load_mcp_tools(self.session)}
        return self

    async def call(self, name, **arguments):
        if self.trace:
            self.trace.emit("corpus_mcp_call", tool=name, arguments=arguments)
        result = unpack_mcp(await asyncio.wait_for(self.tools[name].ainvoke(arguments), timeout=40))
        if not result.get("ok"):
            raise ValueError(str(result.get("error")))
        data = result["data"]
        if self.trace:
            self.trace.emit("corpus_mcp_result", tool=name, result=data)
        return data

    def forwarded(self, name, observer=None, transform=None):
        remote = self.tools[name]
        async def invoke(**kwargs):
            if transform:
                kwargs = transform(name, kwargs)
            result = await self.call(name, **kwargs)
            if observer:
                observer(name, kwargs, result)
            return result
        return StructuredTool.from_function(coroutine=invoke, name=name, description=remote.description, args_schema=remote.args_schema)

    async def close(self):
        await self.stack.aclose()
