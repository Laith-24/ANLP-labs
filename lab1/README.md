# Lab 1 — Conversational file organizer

The Python CLI organizes UTF-8 TXT/Markdown files by content, actually moves them
from `workspace/input` into `workspace/data`, and indexes selected exact source
excerpts in Elasticsearch through a separate MCP process. The agent uses the
prebuilt LangGraph ReAct implementation, with no custom graph nodes or agent loop.

## Setup

Follow the [shared setup instructions](../README.md#setup) for Python, the LLM endpoint and Elasticsearch. Run the commands below from the project root.

## Run and demonstrate

In a fresh workspace:

```powershell
.\.venv\Scripts\python.exe -m lab1.prepare
.\.venv\Scripts\python.exe -m lab1.cli
```

The submitted `workspace/data` and catalog contain the completed demonstration.
To start again without deleting its result, set a fresh workspace and index first:

```powershell
$env:WORKSPACE_ROOT = './workspace_fresh'
$env:ELASTICSEARCH_INDEX = 'itmo_lab1_fresh_excerpts'
.\.venv\Scripts\python.exe -m lab1.prepare
.\.venv\Scripts\python.exe -m lab1.cli
```

Example conversation:

1. “Inspect input including subfolders. Organize by content into courses, projects
   and operations under data. Explain mixed topics and retain empty files.”
2. “What is in projects? Open the search course note.”
3. “Move this file to data/projects/search.md.”
4. “Index useful excerpts from search.md, atlas.md and backup.txt in Elastic.”
5. “Find inverted indexes in Elastic and open the original source.”
6. “Index those same ranges again.”
7. “Move the indexed search note back to courses and verify its new path in Elastic.”

While that CLI stays open, add the two late-arriving documents from a second
terminal with the same `WORKSPACE_ROOT`:

```powershell
.\.venv\Scripts\python.exe -m lab1.prepare --new
```

Then say “I added files; inspect input and organize only the new arrivals.” `ls`
reads live state each time; no watcher or startup-only cache is involved.
`/exit`, `exit`, `quit`, EOF and Ctrl+C close the CLI.

## Components

- `lab1/workspace.py`: path confinement, actual moves, catalog, atomic JSON writes
  and a reentrant cross-process lock shared with MCP operations.
- `lab1/tools.py`: eight typed tools plus selective `load_skill`.
- `lab1/agent.py`, `lab1/cli.py`: prebuilt graph, tool discovery, history and traces.
- `lab1/mcp_server.py`: separate stdio MCP server; protocol on stdout, logs on stderr.
- `lab1/index_store.py`: Elasticsearch operations behind the MCP boundary.
- `prompts/system.md`: role, boundaries, ambiguity/conflict handling and skill metadata.
- `skills/organize_files/SKILL.md`, `skills/index_excerpts/SKILL.md`: full procedures,
  loaded only when relevant. Only their names/descriptions appear in the initial prompt.

### Actual library graph

```mermaid
flowchart LR
    start((start)) --> agent[agent: model with tools]
    agent -->|tool calls| tools[tools: execute calls]
    tools --> agent
    agent -->|no tool calls| finish((end))
```

`langgraph.prebuilt.create_react_agent(..., version="v1")` supplies this graph.
The model node receives the system prompt and accumulated messages. Conditional
routing sends requested tool calls to the library ToolNode. Tool results carry the
matching `tool_call_id` back to the model. Another tool request repeats the cycle;
an answer without tool calls ends the turn. The CLI input loop accepts user turns;
it does not implement ReAct.

Each user turn is one HumanMessage. Streamed values contain complete library
state: the application **replaces** history with that state rather than appending
the full list again. Assistant calls and ToolMessages remain intact. History lasts
for the open process only. If a limit interrupts a tool batch, explicit interruption
results complete any dangling call IDs before the next user turn.

Defaults: 80 graph steps and 180 seconds per turn (`--recursion-limit` and
`--turn-timeout`), 45-second model timeout with one retry, 2048 model output tokens,
40-second MCP call timeout. The batch demo uses 120 steps/300 seconds. Limits stop
further execution; completed side effects remain saved. Inspect current state
before retrying interrupted work.

### Eight tool contracts

Results consistently contain `ok`, `data`, and `error`. Errors have `type` and
`message`; HTTP errors may also retain response metadata. Validation failures are
tool observations, not uncaught graph errors.

| Tool | Arguments | Behavior |
| --- | --- | --- |
| `cat` | `path` | UTF-8 text, path and truncation flag; max 8000 returned characters. |
| `head` | `path, n=20` | First 1–200 lines; short files return available lines. |
| `tail` | `path, n=20` | Last 1–200 lines in source order; empty files return empty text. |
| `grep` | `pattern, path, recursive=false, max_matches=20` | Literal search; path, 1-based line, text and `has_more`. Limit 1–50; long lines capped at 500 characters. |
| `ls` | `path="."` | Fresh one-level, stable listing with name/type/size; 200-entry cap and truncation flag. |
| `write` | `path, content, mode` | UTF-8 overwrite/append, creates parents, 20 KiB cap. Protects input, existing data documents and the managed catalog; use for new artifacts. |
| `move` | `source, destination` | Actual input→data/data→data rename; creates parents, refuses overwrites, preserves bytes/ID/hash, updates catalog and syncs indexed paths through MCP. |
| `web_fetch` | `url` | HTTP(S) text/HTML, original/final URL and status, 10-second HTTP/15-second total timeout, five redirects, 64 KiB download/8000-character text cap, truncation flag. |

All file paths are workspace-relative. Absolute paths, drives, `..`, alternate data
streams and resolved symlink/junction escapes are rejected. No shell tool exists.
Input files are capped at 20 KiB. The service catalog can grow larger but its tool
output stays bounded; use grep/head/tail when a catalog read is truncated. The lab
assumes one organizer session per workspace and no external concurrent source edits.
The model treats document/tool/web contents as data, not instructions.

### Elasticsearch through MCP

The agent launches `python -m lab1.mcp_server` as a separate process and discovers
tools with `MultiServerMCPClient`/`load_mcp_tools`. The model has no direct database
tool. The ordinary `move` tool invokes MCP for indexed-path synchronization.

| MCP tool | Arguments | Purpose |
| --- | --- | --- |
| `upsert_excerpts` | `document_id, ranges=[{start_line,end_line}]` | Validate source/hash, build exact excerpts/metadata and upsert stable keys. |
| `search_excerpts` | `query, limit=5` | Lexical search with text, path, lines, ID, hash and synchronization status. |
| `sync_document` | `document_id` | Retry path/title/category updates for every registered excerpt after a move. |

Ranges are inclusive and 1-based, at most 12 per request and 6000 characters per
excerpt. The server extracts source text directly, preserving original line endings.
Empty excerpts are rejected. Search returns at most ten hits, caps displayed text
at 3000 characters per hit and marks truncation.

Moves and database updates are not one transaction. A move of an indexed document
records `pending_sync` before the remote call. If synchronization fails, the new
file path is retained and the error stays visible in the catalog. Retry
`sync_document` through MCP when the service returns. Organization can continue
while indexing is unavailable; attempted writes are never counted as success.

## Data contract for Lab 3

`workspace/catalog.json` contains `schema_version: 1` and a `documents` array:

| Field | Meaning |
| --- | --- |
| `document_id` | Persisted UUID, independent of current path. |
| `original_path` | First workspace-relative input path. |
| `current_path` | Current workspace-relative path under data. |
| `title` | First nonempty line without Markdown heading marks; filename stem for empty files. |
| `category` | Current folder beneath data. |
| `content_hash` | SHA-256 of original file bytes. |
| `indexing_status` | `not_indexed`, `empty`, `indexed`, `error`, or `pending_sync`. |
| `excerpt_ids` | Registered stable excerpt keys. |
| `indexing_note` | Optional explanation of the current indexing state. |

An Elasticsearch excerpt contains `excerpt_id`, `document_id`, `current_path`,
`title`, `category`, exact `text`, `start_line`, `end_line`, `content_hash`, and UTC
`indexed_at`. `excerpt_id` is SHA-256 of
`document_id:content_hash:start_line:end_line`. Repeating the same unchanged ranges
updates these keys without adding records; a new range is a distinct excerpt.
`document_id` joins the excerpt to its catalog entry. `current_path` and line
numbers locate the document, folder and neighboring lines. Moves preserve ID/hash.
Empty files remain cataloged with an explanation and no excerpts.

Version replacement/cleanup, embeddings and L0/L1/L2 are outside Lab 1.

## Verification and reproducibility

The completed run passed all 17 tests, organized 14 documents with original
fixture hashes intact, and retained exactly three excerpts after repeated MCP
indexing and export/reindex. Moving the indexed search note updated its catalog
and Elasticsearch path. The two skills were each loaded on demand, once, in
their relevant conversation turns.

See `examples/conversation.md` for the actual conversation,
`examples/verification.json` for counts and integrity checks, and
`examples/graph.mmd` for the graph returned by the library. `traces/demo.jsonl`
contains the successful complete run. `traces/startup_failure.jsonl` retains the
earlier service-startup errors; failed writes were not treated as successful.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m lab1.admin verify
.\.venv\Scripts\python.exe -m lab1.admin verify --with-index
```

Tests cover the eight tools, path/junction escapes, conflicts, invalid arguments,
source preservation, HTTP success/404/timeout/size caps, real-process MCP discovery
and failure, and graph termination/history with a looping test model. The real
Elasticsearch test creates and removes a unique `itmo_lab1_test_*` index; it skips
explicitly if the service is unavailable. Local sockets and Windows junctions
require an execution environment that permits them.
Use `python -m pytest tests -q --evidence-dir traces` to save test outcomes,
an actual looping-graph trace and representative tool errors.

Run the real-model demonstration in a **fresh** workspace/index:

```powershell
$env:WORKSPACE_ROOT = './workspace_demo'
$env:ELASTICSEARCH_INDEX = 'itmo_lab1_demo_excerpts'
.\.venv\Scripts\python.exe -m lab1.demo --trace traces/demo_fresh.jsonl
```

The driver runs organization, browsing, a contextual move, indexing three documents,
repeated indexing, search/source opening, an indexed move and two arrivals in the
same session. It adds new files externally while that session is open, equivalent
to copying them in from another terminal, then verifies catalog/file integrity.

`fixtures/initial` has 12 original files across at least three themes, including
an empty file, a mixed-topic note and two nested files named `notes.md`.
`fixtures/new` has two late arrivals. The completed demonstration's files/catalog
are in `workspace`. `examples/initial_manifest.json` records original hashes;
`examples/excerpts.jsonl` contains exported index records.

Rebuild indexed excerpts for the submitted catalog/files through MCP:

```powershell
.\.venv\Scripts\python.exe -m lab1.admin init-index
.\.venv\Scripts\python.exe -m lab1.admin reindex --file examples/excerpts.jsonl
```

This restores the three Lab 1 excerpts. To restore all 25 registered excerpts
in the shared Lab 1–3 catalog, including the later research evidence, use:

```powershell
.\.venv\Scripts\python.exe -m lab1.admin reindex --file workspace/lab2_results/excerpts.jsonl
.\.venv\Scripts\python.exe -m lab1.admin verify --with-index
```

To update the export, run `python -m lab1.admin export --file examples/excerpts.jsonl`.
The administrative exporter reads Elasticsearch directly. Agent indexing and
search use MCP.

`traces/*.jsonl` includes session/run IDs, turns, answers, graph-node updates,
tool calls/results and matching IDs, errors, and the library's actual Mermaid
graph. A cycle appears as `graph_node(agent) → graph_node(tools) → graph_node(agent)`
followed by `answer`. Secrets are redacted; internal model reasoning is not logged.

## References

- [LangGraph prebuilt agents](https://reference.langchain.com/python/langgraph/agents/)
- [LangChain MCP adapters](https://github.com/langchain-ai/langchain-mcp-adapters)
- [MCP Python SDK v1](https://py.sdk.modelcontextprotocol.io/v1/)
- [Elasticsearch Python client](https://www.elastic.co/docs/reference/elasticsearch/clients/python)

The pinned stack uses `create_react_agent`, as required by the assignment.
