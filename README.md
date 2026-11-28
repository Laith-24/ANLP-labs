# ITMO Agent Systems Engineering — Labs 1–4

Four connected Python labs develop a conversational file organizer into a durable
research agent, a navigable search corpus, and a Temporal-driven ingestion and
reporting system. Each lab builds on the earlier implementation.

## Labs

| Lab | Focus | Instructions |
| --- | --- | --- |
| 1 | Conversational file organization, typed tools, skills and Elasticsearch over MCP | [Lab 1](lab1/README.md) |
| 2 | Durable research, context compaction, budgets, artifacts and checkpoint recovery | [Lab 2](lab2/README.md) |
| 3 | L0/L1/L2 navigation, full-text/grep/vector search, deep and exhaustive agents | [Lab 3](lab3/README.md) |
| 4 | Automatic ingestion and scheduled corpus topic reports through Temporal | [Lab 4](lab4/README.md) |

The assignment is included in [itmo_agent_labs_student.html](itmo_agent_labs_student.html).

## Setup

Use Python 3.12 and uv. Install the pinned dependencies from the project root:

```powershell
uv sync --locked
```
Direct dependencies are pinned in `pyproject.toml`; `uv.lock` locks transitive ones.

Copy `.env.example` to `.env.local` only if no private configuration exists. Set:

```dotenv
LLM_BASE_URL=http://your-server:port/v1
LLM_API_KEY=your_api_key
LLM_MODEL=qwen3.8-27b
```

Use a tool-calling, OpenAI-compatible model. `OPENAI_BASE_URL`, `OPENAI_API_KEY`
and `OPENAI_MODEL` are accepted aliases; `LLM_*` settings take precedence over
their aliases. For each variable, process values win over `.env.local`, which
wins over `.env`. The model defaults to the tested
`qwen3.8-27b` when its name is absent. Keys stay outside prompts and tool schemas.

### Elasticsearch

With a working Docker Desktop engine:

```powershell
docker compose up -d --wait
.\.venv\Scripts\python.exe -m lab1.admin init-index
```

Compose pins Elasticsearch 9.1.1, binds port 9200 only to loopback, uses a dedicated
volume and a 512 MiB JVM heap. Authentication is disabled for this local teaching
instance; keep it local.

Alternatively, extract the official Elasticsearch 9.1.1 Windows archive into
`.tools`, producing `.tools/elasticsearch-9.1.1`. Its bundled JDK is sufficient.
Run this in a separate terminal and leave it open:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/start-elastic.ps1
```

This script uses loopback port 9200 and a 512 MiB heap.
The teaching startup settings use absolute disk watermarks (500/300/200 MiB),
and new indices use one primary shard without replicas, suitable for this small
single-node corpus. These settings are not a production capacity configuration.

Optional environment settings: `WORKSPACE_ROOT=./workspace`,
`ELASTICSEARCH_URL=http://localhost:9200`,
`ELASTICSEARCH_INDEX=itmo_lab1_excerpts`, and `ELASTICSEARCH_API_KEY` for an
authenticated service. Use a dedicated teaching index, never a production index.

### Temporal

Temporal is required only for Lab 4. After installing dependencies, download the
verified local CLI and start its development service in a separate terminal:

```powershell
.\.venv\Scripts\python.exe -m lab4.setup_service
.\scripts\start-temporal.ps1
```

Follow [Lab 4's instructions](lab4/README.md) to start the Worker, file detector
and Schedule. The saved demonstration Schedules are paused to prevent unattended
model calls.

## Running the labs

Run Lab 1's conversational organizer from the project root:

```powershell
.\.venv\Scripts\python.exe -m lab1.cli
```

Labs 2 and 3 use `workspace` as their task root. Lab 4 uses the separate
`workspace_lab4` directory. Their READMEs provide the task creation, ingestion,
search, Schedule and pause/resume commands. Use a fresh workspace for new
experiments so the submitted source files and evidence remain intact.

## Verification and saved results

Run the combined regression suite from the project root:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

The latest combined run passed **49 tests**. Integration tests require the local
services and prepared corpus; unavailable integrations are explicitly skipped.

| Lab | Saved demonstration | Evidence |
| --- | --- | --- |
| 1 | 14 organized documents; three stable indexed excerpts; both skills loaded on demand | [Conversation](examples/conversation.md), [verification](examples/verification.json) |
| 2 | 500/60/40-page source analysis, five verified control facts, review/critique comparison, independent web research and process resume | [Comparison verification](workspace/lab2_results/local_comparison_verification.json), [local overview](workspace/lab2_results/local_comparison_overview.md), [web results](workspace/lab2_results/verification.json), [web overview](workspace/lab2_results/web_overview.md) |
| 3 | 42 documents, 378 L2 fragments, all six search combinations; exhaustive coverage of 72/72 fragments and 24 expected mentions | [Functional checks](workspace/lab3_results/functional_checks.json), [demonstration checks](workspace/lab3_results/demonstration_checks.json) |
| 4 | Seven source documents, three complete scheduled reports, one partial report; Worker restart and publication retries | [Demonstration checks](workspace_lab4/lab4_results/demonstration_checks.json), [L0 report history](workspace_lab4/lab4_results/l0.json) |

Detailed measurements, limitations and reproduction commands are in each lab's
README. Failed and partial attempts remain labelled as such in the technical
traces. The technical corpora are synthetic teaching data, not production
benchmarks.

The [final audit snapshot](examples/final_audit.json) records source integrity,
clean index reconstruction, search/navigation checks and Temporal history replay.

## Repository layout

- `lab1/`–`lab4/`: implementations and individual lab documentation.
- `prompts/` and `skills/`: organizer instructions and on-demand procedures.
- `fixtures/` and `tests/`: demonstration inputs and regression checks.
- `workspace/`: shared Lab 1–3 source files, catalog and exported results.
- `workspace_lab4/`: isolated Lab 4 corpus, topic reports and Temporal evidence.
- `traces/`: saved demonstrations and test evidence.

Private settings, environments, model caches and runtime databases are excluded
from Git. Each lab documents reconstruction from the submitted files.
