# Durable state storage for agents

The run made four searches, discovered 40 URLs and read seven pages. Five exact
quotations were verified. The evidence supports product descriptions, rather than
a detailed comparison of durability or performance.

| Option | Supported finding | Sources |
| --- | --- | --- |
| SQLite | An in-process, serverless, transactional SQL database. | [Overview](https://www3.sqlite.org/about.html), [homepage](https://sqlite.org/index.html) |
| PostgreSQL | An open-source object-relational database. | [Homepage](https://www.postgresql.org/) |
| Redis | The saved quotations describe product features and a vendor performance claim; they do not establish persistence guarantees. | [Homepage](https://redis.io/), [downloads](https://redis.io/downloads/) |
| Process memory | No fetched source evaluated this option. | Not evaluated |

## Limits

The run did not verify WAL/fsync behavior, Redis RDB/AOF policies, concurrency,
backup or replication guarantees. Redis performance figures were not independently
tested. These results are insufficient to rank the options or recommend a storage
backend for a specific workload.

## Evidence and coverage

The [saved state](web_state.json) contains the five exact quotations, source URLs,
content hashes, artifact references and the complete research queue. The
[trace](web_trace.jsonl) records searches, reads, failures and model calls.
Unread results and failed fetches remain recorded there; the research did not
cover every discovered URL.
