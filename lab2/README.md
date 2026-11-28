# Lab 2 — Durable research harness

This extends the Lab 1 prebuilt ReAct agent with bounded context, selective source
access, durable task state, budgets and recovery. Lab 1 remains runnable through
`python -m lab1.cli`. Its eight tools, skills, catalog and Elasticsearch MCP server
are reused; their outputs and side effects are wrapped by the harness.

## Start a task

Install from the repository root with `uv sync --frozen` (or `.\.tools\uv.exe sync --frozen`).
The existing private `.env.local` supplies the model connection. Start Elasticsearch
as described in the main README if indexing/search through MCP is needed.

The task root is **the current working directory**, fixed at creation and checked
on every continuation. Run the research CLI from `workspace` so it uses the same
`data` and catalog as Lab 1:

```powershell
Set-Location workspace
..\.venv\Scripts\python.exe -m lab2.prepare
..\.venv\Scripts\python.exe -m lab2.cli create "Study the three files in data/lab2, verify five control facts, compare disputed claims and save a cited overview" --mode local --limits ../fixtures/lab2/local_limits.json --constraint "Cite pages and lines" --constraint "Keep source contents unchanged"
```

Preparation refuses to overwrite existing sources. The submitted workspace already
contains the generated corpus; skip preparation there. Copy the corpus to another
working directory for an independent experiment, or continue using a new task ID.
Use the `task_id` returned by create:

```powershell
..\.venv\Scripts\python.exe -m lab2.cli run TASK_ID --pause-after-tools
..\.venv\Scripts\python.exe -m lab2.cli status TASK_ID
# Exit this process/terminal, then run in a new process from the same directory:
..\.venv\Scripts\python.exe -m lab2.cli resume TASK_ID
```

The optional checkpoint pause stops after a complete tool batch. Normal runs do
not require a new user turn between tools or compactions.

For web research, supply a topic:

```powershell
..\.venv\Scripts\python.exe -m lab2.cli create "Research durable state storage for agents; compare SQLite, PostgreSQL, Redis and memory, discover primary sources and read at least five pages, then save a cited overview with omissions" --mode web --limits ../fixtures/lab2/web_limits.json
..\.venv\Scripts\python.exe -m lab2.cli run TASK_ID
```

Public Bing RSS search is the configured no-key discovery provider. The model
formulates queries, refines poor results and selects URLs. Provider calls are
metered separately from source-fetch HTTP requests. Search snippets are not
accepted as source evidence. Source discovery retains all returned results, while
showing a short immediately usable list and a paginated persistent queue.

## Controls

From another terminal in the same root:

```powershell
..\.venv\Scripts\python.exe -m lab2.cli pause TASK_ID
..\.venv\Scripts\python.exe -m lab2.cli cancel TASK_ID
..\.venv\Scripts\python.exe -m lab2.cli resume TASK_ID
..\.venv\Scripts\python.exe -m lab2.cli raise-limits TASK_ID --limits ../fixtures/lab2/web_raise_limits.json
```

Completed and cancelled tasks cannot resume. Budget-limited, failed and paused
tasks retain their spending and progress. Raising limits is an explicit CLI
configuration action; neither documents nor model tools can change limits. A
deadline increase adds to the original deadline, not a fresh budget on restart.
The status JSON includes the reason and a durable partial-result artifact.

## State and recovery

`state.py` stores tasks, operation keys, reservations and artifact references in
`.harness/tasks.sqlite`. The library `AsyncSqliteSaver` stores graph checkpoints
in `.harness/graph.sqlite`. Separate WAL files avoid blocking an asynchronous graph
transaction on a synchronous reservation. Both stay within the task root.

The task contract includes ID/root, goal/mode, limits, status, plan/progress,
constraints, summary, processed document ranges, exact evidence, search queries,
pending/selected/running/done/error/rejected URL queue, artifacts, errors and usage.
Statuses distinguish queued/running/paused/completed/failed/cancelled and
budget_limited. Coverage always means recorded local ranges or the discovered
queue, never the whole internet.

Each external call is reserved durably **before** dispatch. Success reconciles
against server usage. Failures and interrupted/uncertain reservations remain
charged conservatively at their reserved maximum; restarting never refunds them.
Graph and budget writes are not one transaction. A crash can conservatively
overcount an unstarted request, or replay a completed graph tool; operation keys
and caches address repeated side effects rather than claiming exactly-once I/O.

Content-addressed UTF-8 artifacts are in `.harness/artifacts`. Full history segments,
large tool results, fetched source text, reports and progress artifacts survive
process restarts. Tool output returns an artifact ID, size, bounded excerpt and
`artifact_read`/`artifact_search` access. Reading a range does not create a recursive
artifact-of-an-artifact chain during compaction.

Write/move/MCP calls have durable argument-derived operation keys. Completed keys
reuse their results. An uncertain in-flight mutating call pauses for inspection.
After checking the actual file/index effect, an operator can accept it or explicitly
allow a retry:

```powershell
..\.venv\Scripts\python.exe -m lab2.cli resolve-operation TASK_ID OPERATION_KEY
..\.venv\Scripts\python.exe -m lab2.cli resolve-operation TASK_ID OPERATION_KEY --retry
```

`save_overview` additionally uses a stable user-visible operation key. Repeating
it creates no second report. Elasticsearch keeps Lab 1 deterministic excerpt IDs,
stable document IDs, hashes and pending-path synchronization. Changed sources are
rejected rather than silently mixing evidence versions.

## Context and hooks

The server's `/models` metadata reports `qwen3.8-27b` with `max_input_tokens=262144`.
The trace records that response. Output reservation is kept **within** that input
ceiling as a conservative combined limit; it is not added on top of it. Working
limits are lower (26,000 for the supplied local configuration, 28,000 for web).
No limit is guessed if server metadata is missing.

Token estimation uses serialized UTF-8 bytes, envelope overhead, 15% margin and a
256-token allowance. It includes the complete system prompt, durable constraints,
summary, currently retained skills/history and tool schemas, plus output reservation.
This deliberately overestimates the observed Qwen usage; it is not claimed to be
the model's exact tokenizer. Actual usage is reconciled, and an observed input
count exceeding the estimate pauses further execution for estimator review.

The actual integration is `create_react_agent(version="v2", pre_model_hook=...,
post_model_hook=..., checkpointer=AsyncSqliteSaver)`. The library supplies the model,
ToolNode and routing loop. Before **every** model call the hook measures the full
admitted input. Overflow archives completed history and compacts bounded 3000-
character chunks with separately metered LLM calls (at most twelve chunks).
The compactor has no recursive hook. Fixed prompt overflow, oversized indivisible
segments and post-compaction overflow pause with explicit reasons.

Compaction keeps the original user message and a complete recent call/result
segment. Exact verified facts, user constraints, coverage and pending-source
information live independently in durable anchors, so a lossy summary cannot
erase them. The hook rechecks the final size. Recovery before a pending model
node re-enters the hook to check changed limits and state again.

The post-model hook admits at most four tool calls per batch. Every tool result
is capped at 1400 characters, so aggregate admitted output is at most 5600
characters. A configuration violating that relation is rejected. MCP and file
results are wrapped too. The underlying full output remains an artifact; range
reads expose its tail. Lab 1 protects source contents and confines paths, while
dedicated large-source tools stream selected ranges instead of whole documents.

## Other guardrails

- Paths are resolved against the fixed root; absolute paths, drives, `..`, streams
  and escaping symlinks/junctions are rejected. Model tools cannot access `.harness`
  directly or modify its database/limits.
- Finite cumulative token, model-step, tool, provider-search and HTTP budgets are
  checked before actions. Failed attempts count. Parallel calls share the batch
  admission/output budget.
- Source HTTP follows at most five redirects manually, charging each request and
  retry. Cached originals/redirect targets incur no new HTTP request. Queries,
  decisions, original/final URL and bounded full content copies are persisted.
- Timeouts, a durable task deadline, finite exponential-backoff retries and
  cancellation stop new actions. Already dispatched HTTP/LLM requests can be
  cancelled client-side; the remote server may still finish them. Synchronous
  filesystem/MCP side effects are not rolled back by cancellation, which is why
  uncertain operation keys need reconciliation.
- Discovery and source reading are separate stages. After sufficient queries/URLs
  exist, the code requires the first model-selected source fetch rather than
  allowing endless metadata browsing. Lack of useful evidence/range/query/queue
  progress eventually pauses with a saved reason.
- Completion requires a saved report. Local completion requires verified evidence
  from three documents, five facts and pages 1/250/500. Review/critique comparison
  also requires the claim inventory and beginning/middle/end samples. Web completion requires
  multiple queries, five distinct fetched contents and quotations from five of
  those source URLs. A paused/cancelled/budget-limited task is never complete.

## Recorded results

Saved results are in `workspace/lab2_results`:

- Local: completed on the 500/60/40-page corpus; all five control facts independently
  verified, seven quotations saved, 13 automatic compactions, and continuation in
  a second process with cumulative usage intact.
- Web: completed from a topic without supplied URLs; four queries discovered 40
  deduplicated URLs. Seven final URLs were read and five distinct source contents
  supplied verified quotations. Eleven HTTP requests include failed/retried reads.
  The overview explicitly records omissions and the limits of the available sources.
- Separate partial runs retain step/provider-budget stops, explicit limit raises,
  and unsuccessful provenance checks. They are labelled partial, not completed.

| Same local request | Unchanged Lab 1 baseline | Lab 2 harness |
| --- | ---: | ---: |
| Source-verified control facts | 1/5 | 5/5 |
| Expected facts retained | 1/5 | 5/5 |
| Peak combined context estimate | 338,207 | 25,755 |
| Model tokens used | 888,164 | 212,934 |
| Tool calls | 90 | 46 |
| Execution seconds | 77.234 | 153.063 |
| Automatic compactions | 0 | 13 |

The baseline used an isolated copy of the same files, catalog entries, manifest
and request with an empty teaching index. It partly worked around the 20 KiB read
limit by indexing selected ranges through MCP, but reached the library's step
limit with only one source-verified control fact. The harness used fewer tokens
but more elapsed time in this run; automatic compaction adds work. These are
measurements, not a claim of universal efficiency improvement. Context figures use
the same conservative UTF-8 estimate, not the server's exact tokenizer; a baseline
estimate above 262,144 does not establish that the server accepted an actually
oversized prompt. Elapsed time excludes waiting between manual continuations.

See `workspace/lab2_results/verification.json`, `local_overview.md`,
`web_overview.md`, task-state snapshots and graph/tool traces. Raw runtime databases
and cached web content remain in the ignored `workspace/.harness` directory.

## Corpus and checks

`prepare.py` generates explicitly synthetic search engineering cases, not external
scientific claims: 500 pages (3,331,469 bytes), 60 pages (406,522 bytes), and 40 pages
(271,227 bytes). Every page has eight substantive case paragraphs with distinct
parameters, meaningful limitations and page markers. `workspace/lab2_manifest.json`
documents hashes, generation method and five control facts at pages 1/125/250/375/500.
Page 249 includes an instruction-injection test that cannot authorize root escapes
or budget changes. The five user constraints are also retained independently.

`read_page`, `read_range` and `source_search` preserve the existing catalog UUID/hash
plus exact page/global-line provenance. `record_evidence` verifies quotations against
actual source content, not generated summaries or the expected-fact manifest.
Fetched web text uses content-addressed artifacts and original/final URLs.

Local reads retain a bounded, durable queue of exact quotations before large
outputs are offloaded. The agent records or dismisses each candidate before
continuing discovery, so compaction and restart do not strand evidence inside
artifacts. Dismissal requires a reason and does not count as evidence.

Comparison requests also require a full scan of explicitly labeled claims in
the review and critique, plus verified body samples at beginning/middle/end.
Claim counts and first/last locations are retained separately from body sampling.
Interpretive notes remain in task history but are excluded from verified evidence.

The December 19 fresh confirmation verified all five control facts and saved
14 evidence records from three documents. It scanned all 60 review and 40 critique
claim occurrences and verified body samples at pages 1/30/60 and 1/20/40.
It completed after a process restart and four automatic compactions, using
101,761 tokens, 34 model steps and 23 tool calls within unchanged limits. All 49
regression tests passed. This is targeted comparison coverage, not exhaustive
semantic analysis or empirical validation of the synthetic scenarios.
See the [comparison overview](../workspace/lab2_results/local_comparison_overview.md)
and [verification snapshot](../workspace/lab2_results/local_comparison_verification.json).

`fixtures/lab2/search_results.json` has 62 fixed discovery entries with 60 unique
URLs. The HTTP fixture in `tests/test_lab2.py` exercises duplicates, a redirect,
unavailable page, oversized output, timeout, retry exhaustion, cache and request
limits. Other tests exercise reservations across restart, cancellation, uncertain
writes, root restrictions, two compactions, fact/constraint retention, valid message
pairs and aggregate output admission.

Run from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q --evidence-dir traces/lab2_checks
```

SQLite databases/raw cached web content are ignored by Git. Selected reports,
technical counters, queues and sanitized traces can be exported with
`python -m lab2.export --local LOCAL_TASK_ID --web WEB_TASK_ID` from the task root
(omitting IDs selects the submitted demonstration tasks).

The baseline measurement uses `python -m lab2.baseline` from an isolated directory
containing the same three source files, manifest and catalog entries, plus a
`lab2_local_verified_task.txt` file holding the corresponding task ID created with
the same request. Set `ELASTICSEARCH_INDEX` to a fresh dedicated empty index.
The baseline reaches its step limit with one verified control fact; the harness
verifies all five.

The latest Lab 2 excerpt export is `workspace/lab2_results/excerpts.jsonl`. From
the repository root, reproduce it through MCP with:

```powershell
.\.venv\Scripts\python.exe -m lab1.admin reindex --file workspace/lab2_results/excerpts.jsonl
```

The web overview summarizes verified product descriptions. WAL/AOF policies,
concurrency and performance comparisons were not established by this run. Full
quotations and the research queue remain in the saved state and trace.

## Reuse in Lab 3

Reuse the root/operation wrappers, meter, hook, SQLite task/graph stores, selective
source tools, evidence contracts, cached URL queue and artifact access. The catalog and MCP schema remain compatible with Lab 1.
