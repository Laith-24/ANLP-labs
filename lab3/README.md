# Lab 3 — Hybrid navigational search

The Lab 1 organizer now ingests a complete technical corpus into our own L0/L1/L2
structure. A conversational main agent answers with source quotations or delegates
a natural-language assignment to a separate deep or exhaustive agent. Every agent
uses the Lab 2 harness and the library's prebuilt `create_react_agent`.

The corpus contains 42 original synthetic technical cases and 378 complete source
fragments. These are teaching examples, not measured production results. The
original Lab 1 catalog and files remain in the same workspace. No OpenViking or
other ready-made corpus organizer is used.

## Run

From the project directory, install the pinned environment with `uv sync --locked`.
Keep the existing three endpoint settings in `.env.local`; the shared configuration
loader reads them. Elasticsearch 9.1.1 must be running at `http://localhost:9200`
(override `ELASTICSEARCH_URL` if needed). Docker and standalone Windows startup
options are in the shared README; the Lab 1 README describes the endpoint setup.

Run the following commands from **workspace**, so tasks keep the same confined root:

```powershell
Set-Location workspace
..\.venv\Scripts\python.exe -m lab3.cli prepare-embeddings
..\.venv\Scripts\python.exe -m lab3.cli chat
# Resume a conversation in another process:
..\.venv\Scripts\python.exe -m lab3.cli chat --task-id <conversation-id>
```

For an initial run in a fresh workspace, `lab3.cli prepare-data` creates 40 files
under `input/lab3_initial`, two late arrivals under `arrivals/lab3_new`, and a control
manifest. Do not regenerate fixtures over an existing demonstration. Then invoke
the **actual Lab 1 CLI**, enhanced with the Lab 2 harness:

```powershell
..\.venv\Scripts\python.exe -m lab1.cli --new-files input/lab3_initial --pause-after-tools
# Continue the printed ingestion task ID, retaining progress and counters:
..\.venv\Scripts\python.exe -m lab1.cli --new-files input/lab3_initial --task-id <ingestion-id>
# Separate new-file invocation after the initial corpus exists:
..\.venv\Scripts\python.exe -m lab1.cli --new-files arrivals/lab3_new
```

The ingestion agent inspects batches of four previews and chooses titles,
descriptions, summaries and topic folders from their contents. Its composite tool
calls the existing Lab 1 `move` through MCP and the corpus MCP indexer. Deterministic
code validates IDs, hashes, partitions and positions. The incoming folder is explicit;
it cannot be the task root, `data`, `.harness` or `.corpus`. UTF-8 Markdown/text files
up to 8 MiB are supported. Existing unchanged `(original_path, content_hash)` inputs
reuse their document ID; repeated copies are reported as unchanged and left in the
incoming folder. Repeating an emptied folder is also harmless.

## Storage and embeddings

`workspace/catalog.json` remains the Lab 1 catalog. Its UUID, original/current paths
and SHA-256 hash identify each source. Corpus status adds `corpus_id`, `l1_id`,
`l2_fragments` and `corpus_indexing_status` without replacing Lab 1 excerpt fields.

| Level | Local record and links | Elasticsearch |
|---|---|---|
| L0 | `.corpus/teaching_l0.json`: folders and every document's ID, title, path, hash and fragment count. Document ID is the L1 pointer. Complete cursor-based listings. | No separate index needed. |
| L1 | `.corpus/corpus.sqlite`, `documents`: title, description, agent summary, all sections, inclusive source lines and child fragment IDs. | `itmo_lab3_teaching_l1`; `_id=document_id`. Searchable text joins title, description, summary and section headings. |
| L2 | `fragments`: original text, document/section IDs, ordinal, path, hash, source lines/pages. | `itmo_lab3_teaching_l2`; `_id=fragment_id`. All source parts are indexed. |

Fragment IDs are SHA-256 of `document_id:content_hash:start_line:end_line`.
The partitioner preserves original UTF-8 bytes and line endings, splitting at
sections and roughly 650 characters/12 lines; a long single line stays intact.
Concatenating ordered L2 texts must equal the entire source. Markdown has page 0;
explicit `=== PAGE n ===` markers supply page numbers for paginated text.
Every source read checks the hash and exact line content. Modified source versions
are rejected; replacement/deletion/version management is outside this fixed run.

Both ES mappings use keyword IDs/path/hash/category, integer positions, analyzed
`text`/`title`/`summary`, disabled-object `structure`, and an indexed 384-dimensional
`dense_vector` with cosine similarity. Mappings are strict, with one shard and no
replicas for this local demonstration. `LAB3_INDEX_PREFIX` can change `itmo_lab3`.

Embeddings use **FastEmbed 0.7.3**, **BAAI/bge-small-en-v1.5**, 384 dimensions,
512-token model input limit, two CPU threads, passage/query embedding methods and
cosine scoring. The downloaded ONNX snapshot is
`aa8f8b060edb00e03bfdd08813a2949946c8ba55`. `prepare-embeddings` records SHA-256
fingerprints of the model/tokenizer/configuration files. Later loads are local-only
and reject a changed fingerprint. The submitted lock is in
`workspace/lab3_results/embedding_lock.json`; model binaries stay outside the
submission. Long L1 representations can exceed the encoder's token limit; complete
text remains available for full-text search and navigation.

## Tools and agent behavior

Prompts are in `agents.py`; the original organization/indexing skills remain in
the Lab 1 tool surface. Corpus tools are provided by a separate stdio MCP server
(`mcp_server.py`), alongside the original Lab 1 server.

| Tools | Main/deep | Exhaustive |
|---|---|---|
| `list_l0`, `read_l1`, `read_l2`, `read_source_range` | Yes | Yes, scope-restricted |
| `fulltext_search(level, query, folder, limit)` | ES ranked text search, L1 and L2 | Unavailable |
| `grep_search(level, pattern, folder, cursor)` | Case-sensitive literal substring over stored original text, L1 and L2 | Unavailable; complete frozen-scope variant below |
| `vector_search(level, query, folder, limit)` | ES cosine `script_score`, L1 and L2 | Unavailable |
| `exhaustive_fulltext`, `exhaustive_grep` | Not needed | Complete frozen-scope cursor traversal; no relevance ordering/total cap |
| `configure_scan`, `scan_next`, `scan_assess`, `finish_exhaustive` | Delegated | All-part durable traversal |

`read_l2` returns character ranges, neighboring fragment IDs and its L1 parent.
`read_source_range` opens 1–200 original lines by document ID. Search hits are
discovery pointers; answers require opened L2 or verified child evidence. The six
method/level combinations are separate agent tools, not a fixed retrieval chain.
Folder/document scope is applied before searching. Ranked limits are 1–20;
pagination has page sizes 1–20 with no total-result cap. Full-text exhaustive
pagination uses stable ID sorting and ES `search_after`; complete grep preserves
every matching line. L1 matches are explicitly structure positions, not source
quotations.

The main agent chooses direct/deep/exhaustive routing from the user's words.
`save_answer` validates exact L2 quotes and records IDs, paths, hashes and inclusive
line/page ranges. Conversation IDs retain previous questions and answers across
processes. Main tasks pause between turns; that status means awaiting the next
question, rather than failed research.

The deep agent decomposes the textual assignment into at least two subquestions,
chooses search methods/queries, follows L0/L1/L2 pointers, and compares opened text
from at least two documents after multiple search rounds. Research stages require
source navigation rather than endless browsing of offloaded metadata. It returns
conclusions, exact evidence, open questions, usage and an artifact pointer.

Delegation is **blocking**. The main agent awaits its child and then uses its
returned evidence. Nonblocking launch/status/user-interaction behavior is **not
applicable**. Each child has a separate system prompt, graph thread, conversation,
task row, limits and durable artifacts. The natural-language assignment is saved;
folder/corpus/parent IDs are technical metadata. Resuming a child preserves its
original assignment and checks parent ownership.

## Exhaustive coverage and recovery

Before execution, `freeze_scope` records every document ID/hash and every fragment
ID in a finite L0 folder. A durable `visited` row is pending, issued or done.
`scan_next` reads full original text in batches; issued work repeats after restart
until acknowledged. Each `scan_assess` must cover the exact issued set with a
substantive assessment, including no-match parts. Literal tasks additionally
require every matching original line; omission rejects the entire assessment.
Semantic tasks use a null literal predicate and still inspect all source parts.
No L1 summary, ranked candidate, vector query or top-k tool can prune this scope.
Completion requires every frozen fragment; the main answer retains **all** child
findings, even when they exceed one normal tool output.

```powershell
..\.venv\Scripts\python.exe -m lab3.cli ask 'Read every source part in data/lab3/audit and list every LIMIT- occurrence with exact sources.'
# Standalone small-budget scan, to reproduce partial/resume:
..\.venv\Scripts\python.exe -m lab3.cli scan 'Read all audit source parts and list every literal LIMIT- line.' --folder data/lab3/audit --limits ../fixtures/lab3/partial_scan_limits.json
..\.venv\Scripts\python.exe -m lab3.cli status <scan-id>
..\.venv\Scripts\python.exe -m lab2.cli raise-limits <scan-id> --limits ../fixtures/lab3/resume_scan_limits.json
..\.venv\Scripts\python.exe -m lab3.cli resume <scan-id>
```

`pause`/`cancel` commands use the shared task registry. Coverage includes checked,
issued and pending IDs and document/range totals. Raising limits retains previous
spending; cancellation cannot be resumed. Parent/child token reservations and tool
charges are atomic in the shared TaskDB, so child work also spends the parent's
allowance. Token reconciliation credits the same ancestor reservation once.

The inherited hooks compact automatically, retain the latest user request and
durable source anchors, and recheck the context before dispatch. The observed
model advertises 262,144 tokens; working windows are 32,000, with reserved output
1,800 tokens (child 1,600), tool output 4,000 characters and per-step output 16,000
characters. Full outputs are immutable, range-readable artifacts. Defaults are
main 1.5M tokens/500 model calls/1,000 tools and child 350k/160/240; deadlines and
actual usage are included in exported states. Compaction calls and failed/uncertain
requests also count. The root/symlink guards and untrusted-source policy remain.

There is no cross-system transaction across a file move, ES bulk write and SQLite
commit. Stable UUIDs/fragment keys and persisted moved-input records make a known
retry idempotent; uncertain in-flight operations stay blocked for inspection,
rather than claiming exactly-once external effects. Administrative export verifies
all source and index records before reconciling catalog status.

## Checks and artifacts

`workspace/lab3_results` contains the fixed manifest, generated L0/L1/L2, expected
control sources, embedding lock, functional MCP trace, task traces/states/results
and coverage. `verification.json` records real usage, compactions, process IDs and
peak reserved context. Older failed attempts remain in task traces as diagnostics.

The functional checks passed with 42 L1 records and 378 L2 records. All six search
combinations found their controls. L0 traversal used 14 pages; literal traversal
found all 24 audit mentions across 12 pages. Original bytes and every remote L2
record were checked. Initial ingestion processed 40 documents; the separate
new-folder invocation added two; repeated unchanged inputs left counts at 42/378.
Content-dependent plans include the retention-audit notes under `audit` and the
TXN-042 recovery contract under `storage`; classification is based on source
previews, not filename IDs. The standalone limited scan resumed in another process
and completed all eight documents/72 fragments with all 24 expected mentions.

The delegated exhaustive scan independently checked the same 72/72 fragments and
returned all 24 controls. The main answer saves the complete list and its source
references. Unranked full-text traversal was checked through every page: eight L1
matches across four pages and 32 L2 matches across 16 pages for `case`.
`demonstration_checks.json` validates substantive deep-source quotations, both
complete scans, partial-to-resume counters, parent usage and unchanged-input
idempotency. Provider timeouts/rate limits and earlier stalled research attempts
remain failed/partial in diagnostic traces. The final main-task limit was raised
to 2M tokens with a 60-second request timeout; exported counters include failed
and resumed attempts.

| Completed task | Tokens, including compaction | Model requests | Tools | Compactions | Processes |
|---|---:|---:|---:|---:|---:|
| Initial 40-file ingestion | 121,600 | 55 | 109 | 5 | 3 |
| Two new files | 7,257 | 4 | 10 | 0 | 1 |
| Repeated unchanged inputs | 2,497 | 2 | 2 | 0 | 1 |
| Deep investigation with substantive sources | 199,132 | 66 | 23 | 14 | 3 |
| Delegated exhaustive review | 228,505 | 79 | 39 | 8 | 1 |
| Limited scan, then resume | 228,333 | 79 | 39 | 7 | 2 |

These are cumulative technical counts, including earlier attempts in the same
tasks. The main conversation's total also includes its children; do not add the
child rows to that total again. Its final counters are in `verification.json`.

From the project directory:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q --evidence-dir traces/lab3_checks
Set-Location workspace
..\.venv\Scripts\python.exe -m lab3.checks
..\.venv\Scripts\python.exe -m lab3.export
..\.venv\Scripts\python.exe -m lab3.verify_demo
# Rebuild the ES records from preserved source/catalog and agent-derived summaries:
..\.venv\Scripts\python.exe -m lab3.export --reindex lab3_results/l1.jsonl
```

The combined suite passed 49 tests covering MCP, all six search combinations,
pagination, source integrity, agent isolation, restart, idempotency and shared
budgets. Elasticsearch integration skips when the service or corpus is absent.
These are functional checks; retrieval and answer quality were not benchmarked.

## References

- [FastEmbed setup](https://qdrant.tech/documentation/embeddings/fastembed/)
- [FastEmbed supported models](https://qdrant.github.io/fastembed/examples/Supported_Models/)
- [Elasticsearch dense vectors](https://www.elastic.co/docs/reference/elasticsearch/mapping-reference/dense-vector)
- [LangGraph prebuilt agents](https://reference.langchain.com/python/langgraph/agents/)
