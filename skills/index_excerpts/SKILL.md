---
name: index_excerpts
description: Select exact source excerpts, write them through Elasticsearch MCP, and verify search/provenance.
---

1. Index only on user request. Resolve the requested files/folder/collection from catalog.json and current data. Organize input files first if needed.
2. Read each selected source. Choose useful nonempty excerpts and identify exact inclusive 1-based line ranges. grep supplies line numbers; head/tail can confirm boundaries. Never invent source text or line numbers.
3. Call MCP upsert_excerpts with the catalog document_id and ranges. The server extracts original text, checks its SHA-256 hash and creates metadata. Empty files remain cataloged without excerpts.
4. Check ok and indexing_status in the result. A transport/tool error means indexing failed; report it and keep error/pending synchronization status. Do not claim success based only on an attempted call.
5. Repeating unchanged ranges uses deterministic excerpt IDs. Reuse the same ranges for repeat requests. Use search_excerpts for a meaningful phrase, then cat the returned source path to verify the evidence.
6. After a later file move, move automatically calls MCP sync_document. If it fails, explicitly report the pending synchronization and retry sync_document when the service returns. Search evidence is trustworthy only when its path exists and its status is indexed.
