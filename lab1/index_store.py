"""Elasticsearch implementation used only inside the MCP server/admin commands."""
import hashlib
import os
from datetime import datetime, timezone

from elasticsearch import Elasticsearch
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .config import load_environment
from .workspace import Workspace, digest, ok


class LineRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_line: StrictInt = Field(ge=1)
    end_line: StrictInt = Field(ge=1)


MAPPING = {"dynamic": "strict", "properties": {
    **{key: {"type": "keyword"} for key in ("excerpt_id", "document_id", "current_path", "category", "content_hash")},
    "title": {"type": "text"}, "text": {"type": "text"},
    "start_line": {"type": "integer"}, "end_line": {"type": "integer"}, "indexed_at": {"type": "date"},
}}


class IndexStore:
    def __init__(self, workspace: Workspace):
        load_environment()
        self.workspace = workspace
        self.index = os.getenv("ELASTICSEARCH_INDEX", "itmo_lab1_excerpts")
        auth = {"api_key": os.environ["ELASTICSEARCH_API_KEY"]} if os.getenv("ELASTICSEARCH_API_KEY") else {}
        self.client = Elasticsearch(os.getenv("ELASTICSEARCH_URL", "http://localhost:9200"), request_timeout=8, max_retries=0, **auth)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()

    def ensure(self):
        if not self.client.indices.exists(index=self.index):
            self.client.indices.create(index=self.index, mappings=MAPPING,
                                       settings={"number_of_shards": 1, "number_of_replicas": 0})

    def upsert(self, document_id: str, ranges: list[LineRange]) -> dict:
        with self.workspace.lock:
            return self._upsert(document_id, ranges)

    def _upsert(self, document_id: str, ranges: list[LineRange]) -> dict:
        if not 1 <= len(ranges) <= 12:
            raise ValueError("Select between 1 and 12 exact line ranges per call.")
        doc = self.workspace.document(document_id)
        raw = self.workspace.path(doc["current_path"]).read_bytes()
        if digest(raw) != doc["content_hash"]:
            raise ValueError("Source hash changed; cannot index stale metadata.")
        # splitlines(keepends=True) preserves exact original source text, including CRLF.
        lines = raw.decode("utf-8").splitlines(keepends=True)
        records = []
        for line_range in ranges:
            start, end = line_range.start_line, line_range.end_line
            if end < start or end > len(lines):
                raise ValueError("Invalid inclusive source line range.")
            text = "".join(lines[start - 1:end])
            if not text.strip():
                raise ValueError("Empty excerpts cannot be indexed.")
            if len(text) > 6000:
                raise ValueError("Choose excerpts of at most 6000 characters.")
            key = f"{document_id}:{doc['content_hash']}:{start}:{end}"
            excerpt_id = hashlib.sha256(key.encode()).hexdigest()
            records.append({"excerpt_id": excerpt_id, "document_id": document_id,
                            "current_path": doc["current_path"], "title": doc["title"], "category": doc["category"],
                            "text": text, "start_line": start, "end_line": end, "content_hash": doc["content_hash"],
                            "indexed_at": datetime.now(timezone.utc).isoformat()})
        self.workspace.set_status(document_id, "error", indexing_note="Indexing requested; operation not yet complete.")
        self.ensure()
        # Persist IDs before remote writes so partial failures can be retried safely.
        ids = sorted(set(doc["excerpt_ids"]) | {r["excerpt_id"] for r in records})
        self.workspace.set_status(document_id, "error", excerpt_ids=ids, indexing_note="Index operation in progress; retry on interruption.")
        for record in records:
            self.client.index(index=self.index, id=record["excerpt_id"], document=record, refresh="wait_for")
        # Repair previously pending metadata before claiming the document is synchronized.
        return self.sync(document_id)

    def sync(self, document_id: str) -> dict:
        with self.workspace.lock:
            return self._sync(document_id)

    def _sync(self, document_id: str) -> dict:
        doc = self.workspace.document(document_id)
        if not doc["excerpt_ids"]:
            return ok(document_id=document_id, updated=0, indexing_status=doc["indexing_status"])
        try:
            if digest(self.workspace.path(doc["current_path"]).read_bytes()) != doc["content_hash"]:
                raise ValueError("Source hash no longer matches catalog.")
            for excerpt_id in doc["excerpt_ids"]:
                self.client.update(index=self.index, id=excerpt_id,
                                   doc={"current_path": doc["current_path"], "category": doc["category"], "title": doc["title"]},
                                   refresh="wait_for")
            self.workspace.set_status(document_id, "indexed", indexing_note="All excerpt paths synchronized.")
            return ok(document_id=document_id, updated=len(doc["excerpt_ids"]), excerpt_ids=doc["excerpt_ids"], indexing_status="indexed")
        except Exception:
            self.workspace.set_status(document_id, "pending_sync", indexing_note="Elasticsearch sync failed; retry sync_document or upsert_excerpts.")
            raise

    def search(self, query: str, limit: int) -> dict:
        if not query.strip() or len(query) > 500 or not 1 <= limit <= 10:
            raise ValueError("Use a nonempty query up to 500 characters and limit 1–10.")
        self.ensure()
        response = self.client.search(index=self.index, size=limit,
                                      query={"multi_match": {"query": query, "fields": ["text", "title"]}})
        hits = []
        for hit in response["hits"]["hits"]:
            record = hit["_source"]
            doc = self.workspace.document(record["document_id"])
            record["synchronization_status"] = doc["indexing_status"]
            record["source_exists"] = self.workspace.path(record["current_path"]).is_file()
            record["text_truncated"] = len(record["text"]) > 3000
            record["text"] = record["text"][:3000]
            hits.append(record)
        return ok(hits=hits, total=response["hits"]["total"]["value"])
