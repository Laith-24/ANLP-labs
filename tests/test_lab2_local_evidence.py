import pytest
from types import SimpleNamespace

from langchain_core.messages import HumanMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from lab1.agent import Trace
from lab2.engine import Harness
from lab2.state import TaskDB, Limits
from lab2.tools import ResearchTools


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = TaskDB(tmp_path)
    task = db.create("Compare source rules and preserve exact citations", "local", Limits(tool_chars=500, step_chars=2000))
    db.control(task, "running", "test")
    db.workspace.path("data/notes.md").write_bytes(
        b"# Notes\n=== PAGE 1 ===\nRULE: preserve stable document identity.\n"
        b"=== PAGE 250 ===\nRULE: inspect uncertain external effects before retry.\n"
        b"=== PAGE 500 ===\nRULE: retain cumulative spending after restart.\n")
    research = ResearchTools(db, task, None, Trace(tmp_path/"trace.jsonl"))
    return db, task, research


def test_offloaded_search_keeps_source_pairs_and_resume_admits_evidence(local):
    db, task, research = local
    tools = {t.name:t for t in research.make()}
    result = tools["source_search"].invoke({"path":"data/notes.md", "pattern":"RULE:"})
    assert research.bound(result, "source_search")["offloaded"]
    restored = TaskDB(db.root).get(task)["state"]
    quotes = list(restored["local_quotes"].values())
    assert [q["page"] for q in quotes] == [1,250,500]
    assert all(q["status"] == "pending" for q in quotes)
    harness = Harness(db.root, task)
    class Model:
        def bind_tools(self, definitions, **kwargs):
            return definitions, kwargs
    harness.model = Model()
    definitions, options = harness.local_model(restored, list(tools.values()))
    assert options["tool_choice"] == "required"
    assert {d["function"]["name"] for d in definitions} == {"record_evidence", "dismiss_local_quote"}
    record = next(d for d in definitions if d["function"]["name"] == "record_evidence")
    props = record["function"]["parameters"]["properties"]
    assert props["source"]["enum"] == [quotes[0]["source"]]
    assert props["quote"]["enum"] == [quotes[0]["quote"]]
    assert "page" in record["function"]["parameters"]["required"]
    for candidate in quotes:
        tools["record_evidence"].invoke({"source":candidate["source"], "quote":candidate["quote"],
                                         "page":candidate["page"], "note":"Exact rule relevant to the task"})
    state = db.get(task)["state"]
    assert len(state["evidence"]) == 3 and not harness.local_candidates(state)
    assert {e["page"] for e in state["evidence"]} == {1,250,500}
    # Repeated discovery does not requeue already-recorded quotations.
    tools["source_search"].invoke({"path":"data/notes.md", "pattern":"RULE:"})
    assert len(db.get(task)["state"]["local_quotes"]) == 3


def test_candidate_dismissal_is_durable_and_not_evidence(local):
    db, task, research = local
    tools = {t.name:t for t in research.make()}
    tools["read_page"].invoke({"path":"data/notes.md", "page":1})
    candidate = next(iter(db.get(task)["state"]["local_quotes"].values()))
    tools["dismiss_local_quote"].invoke({"candidate_id":candidate["candidate_id"], "reason":"This identity rule is outside the selected research question"})
    state = TaskDB(db.root).get(task)["state"]
    assert state["local_quotes"][candidate["candidate_id"]]["status"] == "dismissed"
    assert not state["evidence"]
    tools["read_page"].invoke({"path":"data/notes.md", "page":1})
    assert not Harness(db.root, task).local_candidates(db.get(task)["state"])


def test_changed_source_cannot_validate_a_queued_quote(local):
    db, task, research = local
    tools = {t.name:t for t in research.make()}
    tools["read_page"].invoke({"path":"data/notes.md", "page":1})
    quote = next(iter(db.get(task)["state"]["local_quotes"].values()))
    db.workspace.path("data/notes.md").write_bytes(b"Replacement version\n")
    with pytest.raises(ValueError, match="Source changed"):
        tools["record_evidence"].invoke({"source":quote["source"], "quote":quote["quote"], "page":quote["page"], "note":"Must be rejected"})
    assert not db.get(task)["state"]["evidence"]


def test_range_candidates_keep_their_own_page_across_markers(local):
    db, task, research = local
    tools = {t.name:t for t in research.make()}
    tools["read_range"].invoke({"path":"data/notes.md", "start_line":2, "end_line":5})
    candidates = list(db.get(task)["state"]["local_quotes"].values())
    assert [c["page"] for c in candidates] == [1,250]


def test_comparison_scan_finds_late_claim_and_requires_body_evidence(local):
    db, task, research = local
    path = "data/systems_review.md"
    lines = ["# Review\n"]
    for page in range(1, 7):
        lines += [f"=== PAGE {page} ===\n",
                  f"Experiment {page} compares checkpoint behavior with external writes and failures across multiple deployments. More context follows.\n",
                  "REVIEW CLAIM: A checkpoint alone guarantees external write consistency.\n"]
    lines += ["REVISED CLAIM: External writes require durable operation keys and reconciliation.\n"]
    db.workspace.path(path).write_text("".join(lines), encoding="utf-8")
    tools = {t.name:t for t in research.make()}
    scan = tools["review_source"].invoke({"path":path})
    assert scan["page_count"] == 6 and scan["sampled_pages"] == [1,3,6]
    assert len(scan["claims"]) == 2
    assert scan["claims"][0]["occurrences"] == 6
    assert scan["claims"][1]["first"]["page"] == 6
    candidates = list(db.get(task)["state"]["local_quotes"].values())
    assert len(candidates) == 5
    # One opening quotation must not unlock comparison synthesis.
    first = candidates[0]
    tools["record_evidence"].invoke({"source":path,"quote":first["quote"],"page":first["page"],"note":"Opening claim"})
    harness = Harness(db.root, task)
    gaps = harness.comparison_gaps(db.get(task)["state"])
    assert len(gaps) == 1 and len(gaps[0]["missing"]) == 4
    for c in candidates[1:]:
        tools["record_evidence"].invoke({"source":path,"quote":c["quote"],"page":c["page"],"note":"Comparison evidence"})
    assert not harness.comparison_gaps(TaskDB(db.root).get(task)["state"])
    assert TaskDB(db.root).get(task)["state"]["source_reviews"][path] == scan


def test_intro_evidence_cannot_bypass_comparison_scan(local):
    db, task, research = local
    path = "data/retrieval_critique.md"
    db.workspace.path(path).write_text("# Critique\nIntroductory context only.\n", encoding="utf-8")
    tools = {t.name:t for t in research.make()}
    tools["record_evidence"].invoke({"source":path,"quote":"Introductory context only.","note":"Introduction"})
    gaps = Harness(db.root, task).comparison_gaps(db.get(task)["state"])
    assert gaps == [{"path":path,"needs":"review_source scan"}]


async def test_context_admission_counts_only_current_scoped_tools(local):
    db, task, research = local
    tools = research.make()
    next(t for t in tools if t.name == "read_page").invoke({"path":"data/notes.md", "page":1})
    harness = Harness(db.root, task)
    class Model:
        def bind_tools(self, definitions, **kwargs):
            return SimpleNamespace(kwargs={"tools":[convert_to_openai_tool(t) for t in definitions]})
    harness.model = Model()
    harness.local_tools = tools
    # A large unavailable inventory must not trigger compaction or a false pause.
    harness.schemas = [{"description":"Unavailable tool documentation " * 2000}]
    harness.window = 262144
    result = await harness.before_model({"messages":[HumanMessage(content="Continue the task")]})
    assert result["llm_input_messages"]
    assert db.get(task)["state"]["compactions"] == 0
    assert db.get(task)["state"]["peak_context"] <= harness.limits.working_context


def test_report_does_not_present_interpretive_notes_as_verified(local):
    db, task, research = local
    tools = {t.name:t for t in research.make()}
    evidence = tools["record_evidence"].invoke({"source":"data/notes.md", "page":1,
        "quote":"RULE: preserve stable document identity.",
        "note":"Unsupported interpretation about an unrelated document"})
    report = tools["save_overview"].invoke({"content":"A source-backed identity rule."})
    text = db.read_artifact(report["artifact_id"])
    assert evidence["quote"] in text
    assert evidence["note"] not in text
    assert db.get(task)["state"]["evidence"][0]["note"] == evidence["note"]
