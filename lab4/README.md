# Lab 4 — Temporal ingestion and topic reports

Two real Temporal Workflows automate the existing agents: `IngestionWorkflow`
indexes stable new files, and `TopicWorkflow` produces a separate whole-corpus
topic report. Temporal coordinates execution, retries and the Schedule. All LLM,
MCP, Elasticsearch and file operations run inside Activities.

The demonstration uses `workspace_lab4` and corpus ID `lab4_demo`, preserving
Lab 3's frozen corpus. The sources are seven original synthetic technical notes:
four initial files, two arrivals, then a solar-energy note introducing a new topic.
They are teaching examples, not measured production findings.

## Setup and startup

Install Python 3.12 and uv, then run from the project root:

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m lab4.setup_service
# Run each service in its own terminal:
.\scripts\start-elastic.ps1
.\scripts\start-temporal.ps1
```

The installer downloads the official **Temporal CLI 1.10.1** Windows amd64 archive
and verifies its published SHA-256. This CLI includes **Temporal Server 1.32.2**
and **UI 2.56.4**. The Python SDK is pinned to **temporalio 1.37.0** in the shared
lockfile. The server binds to loopback, uses `.tools/temporal/lab4-dev.sqlite`,
and exposes gRPC on `localhost:7233` and the UI at
[localhost:8233](http://localhost:8233). Elasticsearch remains on loopback port 9200.
Development mode has no authentication and is intended for local use.

In a separate terminal, from a fresh demonstration root:

```powershell
New-Item -ItemType Directory -Force workspace_lab4
Set-Location workspace_lab4
..\.venv\Scripts\python.exe -m lab4.prepare
..\.venv\Scripts\python.exe -m lab3.cli prepare-embeddings
```

The existing private `.env.local` supplies the LLM address/key/model. No Temporal
credentials are needed locally. Embeddings reuse the pinned FastEmbed/BGE model
from Lab 3, with SHA-256 fingerprints. `prepare` reuses the local Lab 3 model cache
when available; otherwise `prepare-embeddings` downloads it. Do not copy model
binaries, private environment files or service databases into the submission.

Start a Worker and detector in separate terminals, **both from workspace_lab4**:

```powershell
..\.venv\Scripts\python.exe -m lab4.worker
..\.venv\Scripts\python.exe -m lab4.cli detect --stable-seconds 2 --poll 1
```

Copy Markdown/text files into `input`; do not run an indexer for each arrival.
For example, in another terminal at the same root:

```powershell
Copy-Item ../fixtures/lab4/arrival_retry.md input/arrival_retry.md.tmp
Move-Item input/arrival_retry.md.tmp input/arrival_retry.md
Copy-Item ../fixtures/lab4/arrival_checkpoint.md input/arrival_checkpoint.md
```

The detector ignores temporary extensions, waits for an unchanged size/mtime,
then hashes the bytes and checks size/mtime again. Use temporary-file rename for
writers that may pause longer than the stability interval. UTF-8 `.md`/`.txt`
files are limited to 8 MiB. Root and symlink checks apply before reading content.
Restarting detection rescans input, including files added while it was stopped.

## Workflow and durability rules

| Component | Behavior |
|---|---|
| Detector | Starts `lab4-ingest-<root/corpus scope>-SHA256(path:hash)` after stability checks. Existing recorded IDs remain valid. A local arrival record protects the start/ack window; Temporal rejects duplicate Workflow IDs. |
| Prepare ingestion Activity | Captures the single allowed file/hash and reserves a deterministic harness task ID. It does not import the entire input folder accidentally. |
| Run ingestion Activity | Calls the existing Lab 1/3 organizer through `CorpusHarness`, including content-dependent folder/summary choices, actual file moves and MCP L0/L1/L2/ES indexing. |
| Prepare topics Activity | Freezes all ordinary L0 source IDs/paths/hashes at the start of that period, excluding generated reports. |
| Analyze topics Activity | Runs the prebuilt ReAct agent through the Lab 2 harness. Reads every frozen L1, opens supporting L2 and records one source-backed assessment per document; then groups related topics. |
| Publish topics Activity | Creates a stable report ID/path, catalog entry, L0 report entry and latest pointer. A retry reuses the existing report. |

The detector is a filesystem scanner, not an application scheduler. Temporal's
real Schedule provides periodic execution; no custom timer dispatches report jobs.
Workflows contain only deterministic coordination and Activity calls. They pass
IDs, status, counters and small metadata. Full L1/text/report content stays in the
local harness artifacts and source files rather than Workflow history.

Activities have finite retries: three attempts, starting at two seconds and capped
at ten seconds. Prepare operations have 30-second timeouts; agent Activities have
20-minute Start-To-Close, 45-minute Schedule-To-Close and 12-second heartbeat
timeouts. Heartbeats every two seconds report task identity and usage. Publication
has a 45-second timeout. A single Worker admits one Activity at a time to bound
local LLM/SQLite resource use. Increasing Worker count requires shared durable
storage and appropriate LLM capacity; this implementation targets one local host.

Task identities are derived from the Workflow business ID, so Activity retries and
explicit Workflow resets reuse the same TaskDB row and graph checkpoint. A Worker
restart does not reset token/tool counts or the frozen scope. The shared harness
keeps context/output/root limits, automatic compaction, immutable artifacts,
deadline checks and conservative charging for failed model requests. Defaults are
400k tokens, 160 model requests, 240 tool calls, 32k working context, 1,800 reserved
output tokens and a 60-second provider request timeout per task.

Duplicate file events do not create a second document. Stable UUID/hash/fragment
identities from Lab 3 and the original move/catalog machinery remain in use.
Folder-only agent choices are normalized to include the original filename, and
the base move tool rejects extensionless destination files. Source contents are
never rewritten. Replacement/deletion of indexed documents is outside this lab.

If an external outage exhausts ingestion retries, the file remains available and
the Workflow is failed. After restoring the service, explicitly retry failed
ingestion without inventing a new file identity:

```powershell
..\.venv\Scripts\python.exe -m lab4.cli retry-failed-ingestion
```

This uses Temporal's reset operation and retains the original harness task ID.
It is separate from the finite automatic Activity retry policy. Uncertain external
writes remain subject to the Lab 2 operation checks; Temporal itself does not
guarantee exactly-once side effects or an atomic transaction across file/ES/SQLite.

## Schedule and reports

```powershell
..\.venv\Scripts\python.exe -m lab4.cli schedule-create --interval 180
..\.venv\Scripts\python.exe -m lab4.cli schedule-status
..\.venv\Scripts\python.exe -m lab4.cli schedule-pause
..\.venv\Scripts\python.exe -m lab4.cli schedule-resume
..\.venv\Scripts\python.exe -m lab4.cli schedule-delete
..\.venv\Scripts\python.exe -m lab4.cli status <workflow-id>
```

The interval is configurable (minimum ten seconds); the live demonstration uses
60 seconds. Overlap policy is **SKIP**, so a previous active report prevents a
second overlapping execution. Missed overlapping periods are not queued.
New sources arriving after the frozen list enter a later report.

Reports live at `data/_reports/topics_<stable-UUID>.md`. They include UTC period,
Workflow/task identity, complete/partial status, coverage, topic descriptions,
related source IDs/paths, exact L2 quotes/fragment IDs/line references, full frozen
scope, errors and omissions. The agent cannot mark complete without every frozen
L1 being examined and every document having verified L2 evidence.
`--max-topics` (default five, configurable from one to twenty) bounds the number
of broad report topics. Related preliminary labels must be merged to fit that
limit; it never limits the source scope or allows dropping a document.

The corpus SQLite database adds `corpus_reports(id, corpus, period, record)`;
these records are separate from ordinary `documents`/`fragments`. L0 has `reports`
history and `latest_report`. The latest pointer includes partial reports, whose
status is explicit. Generated reports never enter `Corpus.documents()` and are
therefore excluded from future analysis. This avoids reports about reports.
The Lab 1 catalog also records the stable report ID, path, hash and report kind.

Open report history and the original report through the corpus MCP server:

```powershell
..\.venv\Scripts\python.exe -m lab4.cli reports
..\.venv\Scripts\python.exe -m lab4.cli read-report <report-document-id>
```

`list_reports` has complete pagination; `read_report` checks the published hash and
supports all character ranges. Report publication is idempotent across crashes
after the file write or after catalog/registry commits; stable files and IDs are
reconciled rather than duplicated. A partial run publishes unread IDs and cannot
claim complete coverage. If infrastructure retries exhaust, the Workflow still
attempts an explicitly partial report from saved progress.

## Live demonstration and checks

Saved checks cover **7 source documents, 28 L2 fragments, three complete scheduled
reports and one partial report**. The first two reports cover six and seven
sources; the third groups seven sources into five topics. Worker restart retained
the task ID and 1,510 spent tokens. Publication retries reused the report ID.
The budget-limited report lists all seven unread sources. Both Schedules are
paused. The latest combined suite passed **49 regression tests**.

From a fresh prepared root, the driver starts its own Worker and detector on the
`itmo-lab4-demo` task queue:

```powershell
..\.venv\Scripts\python.exe -m lab4.demo
..\.venv\Scripts\python.exe -m lab4.export
..\.venv\Scripts\python.exe -m lab4.verify_demo
```

The driver uses fixed demonstration Schedule names. For a fresh reproduction
while retaining the existing Service history, start another local dev server with
a new database and port:

```powershell
# From the project root, in a service terminal:
.\.tools\temporal\temporal.exe server start-dev --ip 127.0.0.1 --port 7234 --ui-port 8234 --db-filename .tools/temporal/lab4-fresh.sqlite
# In the fresh workspace's command terminal, before running the driver:
$env:TEMPORAL_ADDRESS = 'localhost:7234'
```

Prepare an empty workspace as above and use that root for the driver/export/checks.
This leaves the submitted demonstration and original Service history intact.

The driver tests arrivals, duplicate events, detector/Worker restarts, scheduled
reports, a new topic, budget exhaustion and publication retries. Fault injection
is opt-in. It stops its processes and pauses the Schedule afterward; the local
Temporal and Elasticsearch services remain running.

`workspace_lab4/lab4_results` contains manifests, L0/L1/L2 exports, reports,
Workflow histories, Activity attempts, restart snapshots, harness traces and
range-readable artifacts. Failed attempts retain their status. Source-path and
report-link corrections have separate audit traces with IDs and hashes.

From the project root, run all regression tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q --evidence-dir traces/lab4_checks
```

Tests cover frozen scope, late arrivals, task/counter reuse, complete-versus-partial
publication, crash-after-file recovery, report history/latest pointers, report
exclusion, exact source validation, detector stability/restart and filename safety.
The live verification additionally checks actual scheduled runs and Activity
attempts across different Worker processes. Socket/MCP tests require an environment
that permits local sockets; the Windows restricted sandbox can block asyncio's
socket pair.

To reconstruct indexes/navigation from the submitted source files, catalog and
generated records, run from workspace_lab4:

```powershell
..\.venv\Scripts\python.exe -m lab3.cli prepare-embeddings
..\.venv\Scripts\python.exe -m lab3.export --corpus-id lab4_demo --reindex lab4_results/l1.jsonl
..\.venv\Scripts\python.exe -m lab4.restore --manifest lab4_results/l0.json
```

This rebuilds corpus search/navigation, not the Temporal execution history. Fresh
Workflow demonstrations require the Service, Worker, detector and real Schedule.

## References

- [Temporal Python SDK](https://docs.temporal.io/develop/python)
- [Python Schedules and overlap policy](https://docs.temporal.io/develop/python/workflows/schedules)
- [Activity timeouts and heartbeats](https://docs.temporal.io/develop/python/activities/timeouts)
- [Idempotency and finite retries](https://docs.temporal.io/develop/python/best-practices/error-handling)
- [Official Temporal CLI](https://github.com/temporalio/cli)
