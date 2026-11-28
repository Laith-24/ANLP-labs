from contextlib import AsyncExitStack
from types import SimpleNamespace

from lab1.agent import Trace
from lab2.state import Limits, TaskDB
from lab2.tools import ResearchTools
from lab2.web import WebResearch
from lab3.agents import CorpusHarness
from lab3.scans import Scans
from test_lab3 import local_corpus


async def test_lab3_exhaustive_toolset_has_no_ranked_or_vector_modes(tmp_path, monkeypatch):
    corpus, doc, text, fragments = local_corpus(tmp_path)
    monkeypatch.chdir(corpus.root)
    db = TaskDB(corpus.root)
    task_id = db.create("Read every original part and list LIMIT- lines", "exhaustive", Limits())
    db.state(task_id, role="exhaustive", corpus_id="teaching", scope_folder="data/test", children=[])
    Scans(corpus).freeze(task_id, db.get(task_id)["state"]["goal"], "data/test")
    harness = CorpusHarness(corpus.root, task_id)
    trace = Trace(corpus.root / "trace.jsonl")
    source = ResearchTools(db, task_id, WebResearch(db, task_id, trace), trace)
    async with AsyncExitStack() as stack:
        tools = await harness.toolset(SimpleNamespace(stack=stack, tools=[], workspace=corpus.ws), source)
        names = {tool.name for tool in tools}
        assert {"scan_next", "scan_assess", "exhaustive_fulltext", "exhaustive_grep", "read_l2"} <= names
        assert not {"vector_search", "fulltext_search", "grep_search", "search_excerpts", "grep"} & names
    await harness.close_extensions()
    corpus.close()
