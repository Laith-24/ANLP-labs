"""Own L0/L1/L2 schema, complete source fragmentation and stable navigation."""
import base64
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk
from filelock import FileLock

from lab1.config import load_environment
from lab1.workspace import Workspace, digest
from .embeddings import DIMENSIONS, encoder


def cursor_encode(offset, signature):
    return base64.urlsafe_b64encode(json.dumps({"offset": offset, "signature": signature}).encode()).decode()


def cursor_decode(cursor, signature):
    if not cursor:
        return 0
    data = json.loads(base64.urlsafe_b64decode(cursor))
    if data["signature"] != signature or not isinstance(data["offset"], int) or data["offset"] < 0:
        raise ValueError("Cursor does not belong to this query/scope.")
    return data["offset"]


def paginate(items, cursor, page_size, signature):
    if not 1 <= page_size <= 20:
        raise ValueError("Page size must be 1–20; it is not a total result cap.")
    offset = cursor_decode(cursor, signature)
    page = items[offset:offset + page_size]
    following = offset + len(page)
    return {"items": page, "total": len(items), "next_cursor": cursor_encode(following, signature) if following < len(items) else None}


def fragment_source(doc, text):
    lines = text.splitlines(keepends=True)
    fragments, sections = [], []
    start, title, section_index, page = 1, "Preamble", 0, 0
    buffer = []
    fragment_pages = []

    def flush():
        nonlocal buffer, start, fragment_pages
        if not buffer:
            return
        end = start + len(buffer) - 1
        fragment_id = digest(f"{doc['document_id']}:{doc['content_hash']}:{start}:{end}".encode())
        section_id = f"{doc['document_id']}:section:{section_index}"
        fragments.append({"fragment_id": fragment_id, "document_id": doc["document_id"], "section_id": section_id,
                          "ordinal": len(fragments), "title": doc["title"], "section_title": title,
                          "current_path": doc["current_path"], "category": doc["category"], "content_hash": doc["content_hash"],
                          "start_line": start, "end_line": end, "start_page": min(fragment_pages), "end_page": max(fragment_pages),
                          "text": "".join(buffer)})
        buffer, fragment_pages = [], []

    for number, line in enumerate(lines, 1):
        marker = re.match(r"^=== PAGE (\d+) ===", line)
        if marker:
            page = int(marker[1])
        heading = line.startswith("## ")
        if heading:
            flush()
            section_index += 1
            title = line[3:].strip()
            sections.append({"section_id": f"{doc['document_id']}:section:{section_index}", "title": title, "start_line": number})
        if buffer and (sum(map(len, buffer)) + len(line) > 650 or len(buffer) >= 12):
            flush()
        # Long lines are retained whole; read_l2_range provides access beyond tool output caps.
        if not buffer:
            start = number
        buffer.append(line)
        fragment_pages.append(page)
    flush()
    for fragment in fragments:
        if not any(section["section_id"] == fragment["section_id"] for section in sections):
            sections.insert(0, {"section_id": fragment["section_id"], "title": fragment["section_title"], "start_line": fragment["start_line"]})
    for section in sections:
        children = [f for f in fragments if f["section_id"] == section["section_id"]]
        section.update(fragment_ids=[f["fragment_id"] for f in children], end_line=children[-1]["end_line"])
    assert "".join(fragment["text"] for fragment in fragments) == text
    return sections, fragments


class Corpus:
    def __init__(self, root: Path, corpus_id="teaching", embedder=None):
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", corpus_id):
            raise ValueError("Invalid corpus_id.")
        self.ws = Workspace(root)
        self.root, self.corpus_id = self.ws.root, corpus_id
        self.folder = self.ws.path(".corpus")
        self.folder.mkdir(exist_ok=True)
        self.path = self.ws.path(".corpus/corpus.sqlite")
        self.lock = FileLock(str(self.ws.path(".corpus/write.lock")), timeout=40)
        self.embedder = embedder
        load_environment()
        self.prefix = os.getenv("LAB3_INDEX_PREFIX", "itmo_lab3")
        if not re.fullmatch(r"[a-z0-9_-]{1,60}", self.prefix):
            raise ValueError("Invalid index prefix.")
        kwargs = {"api_key": os.environ["ELASTICSEARCH_API_KEY"]} if os.getenv("ELASTICSEARCH_API_KEY") else {}
        self.es = Elasticsearch(os.getenv("ELASTICSEARCH_URL", "http://localhost:9200"), request_timeout=15, max_retries=0, **kwargs)
        with self.connect() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, corpus TEXT, path TEXT, hash TEXT, original TEXT, record TEXT);
              CREATE TABLE IF NOT EXISTS fragments(id TEXT PRIMARY KEY, doc TEXT, ordinal INTEGER, record TEXT);
              CREATE TABLE IF NOT EXISTS scans(task TEXT PRIMARY KEY, corpus TEXT, request TEXT, scope TEXT, pattern TEXT, configured INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS visited(task TEXT, fragment TEXT, status TEXT, assessment TEXT, PRIMARY KEY(task,fragment));
              CREATE TABLE IF NOT EXISTS corpus_reports(id TEXT PRIMARY KEY, corpus TEXT, period TEXT, record TEXT);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def index(self, level):
        if level not in ("L1", "L2"):
            raise ValueError("Choose L1 or L2.")
        return f"{self.prefix}_{self.corpus_id}_{level.lower()}"

    def vectors(self):
        if self.embedder is None:
            self.embedder = encoder(str(self.root))
        return self.embedder

    def ensure_indices(self):
        common = {key: {"type": "keyword"} for key in ("corpus_id", "document_id", "fragment_id", "section_id", "current_path", "category", "content_hash")}
        common.update({"text": {"type": "text"}, "title": {"type": "text"}, "summary": {"type": "text"},
                       "ordinal": {"type": "integer"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
                       "start_page": {"type": "integer"}, "end_page": {"type": "integer"},
                       "embedding": {"type": "dense_vector", "dims": DIMENSIONS, "index": True, "similarity": "cosine"},
                       "structure": {"type": "object", "enabled": False}})
        for level in ("L1", "L2"):
            index = self.index(level)
            if not self.es.indices.exists(index=index):
                self.es.indices.create(index=index, mappings={"dynamic": "strict", "properties": common},
                                       settings={"number_of_shards": 1, "number_of_replicas": 0})

    def catalog_doc(self, document_id):
        return self.ws.document(document_id)

    def imported(self, original_path, content_hash):
        with self.connect() as db:
            rows = db.execute("SELECT record FROM documents WHERE corpus=? AND original=? AND hash=?", (self.corpus_id, original_path, content_hash)).fetchall()
        return json.loads(rows[0][0]) if rows else None

    def upsert(self, document_id, title, description, summary):
        if not title.strip() or not 15 <= len(summary) <= 1400 or not 10 <= len(description) <= 500:
            raise ValueError("Provide a content-derived title, 10–500 character description and 15–1400 character summary.")
        with self.lock:
            doc = self.catalog_doc(document_id)
            raw = self.ws.path(doc["current_path"]).read_bytes()
            if digest(raw) != doc["content_hash"]:
                raise ValueError("Source changed; version replacement is not supported.")
            text = raw.decode("utf-8")
            if not text.strip():
                raise ValueError("Empty documents remain in the Lab 1 catalog but have no L2 content.")
            doc = {**doc, "title": title, "description": description, "summary": summary, "corpus_id": self.corpus_id}
            self.ws.set_status(document_id, doc["indexing_status"], corpus_indexing_status="pending", corpus_id=self.corpus_id)
            sections, fragments = fragment_source(doc, text)
            structure_text = "\n".join(s["title"] for s in sections)
            l1 = {**doc, "sections": sections, "fragment_count": len(fragments),
                  "text": title + "\n" + description + "\n" + summary + "\n" + structure_text}
            self.ensure_indices()
            embeddings = self.vectors().passages([l1["text"], *[fragment["text"] for fragment in fragments]])
            actions = [{"_index": self.index("L1"), "_id": document_id,
                        "_source": {"document_id": document_id, "corpus_id": self.corpus_id, "current_path": doc["current_path"],
                                    "category": doc["category"], "content_hash": doc["content_hash"], "title": title,
                                    "summary": summary, "text": l1["text"], "structure": sections, "embedding": embeddings[0]}}]
            for fragment, vector in zip(fragments, embeddings[1:]):
                record = {key: value for key, value in fragment.items() if key != "section_title"}
                actions.append({"_index": self.index("L2"), "_id": fragment["fragment_id"],
                                "_source": {**record, "corpus_id": self.corpus_id, "embedding": vector}})
            bulk(self.es, actions, refresh="wait_for", raise_on_error=True)
            with self.connect() as db:
                db.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?)",
                           (document_id, self.corpus_id, doc["current_path"], doc["content_hash"], doc["original_path"], json.dumps(l1)))
                for fragment in fragments:
                    db.execute("INSERT OR REPLACE INTO fragments VALUES(?,?,?,?)",
                               (fragment["fragment_id"], document_id, fragment["ordinal"], json.dumps(fragment)))
            self.write_l0()
            self.ws.set_status(document_id, doc["indexing_status"], corpus_indexing_status="indexed", corpus_id=self.corpus_id,
                               l1_id=document_id, l2_fragments=len(fragments))
            return {"document_id": document_id, "fragments": len(fragments), "current_path": doc["current_path"], "status": "indexed"}

    def documents(self, folder="", document_ids=None):
        with self.connect() as db:
            rows = db.execute("SELECT record FROM documents WHERE corpus=? ORDER BY id", (self.corpus_id,)).fetchall()
        result = [json.loads(row[0]) for row in rows]
        if folder:
            normalized = self.ws.relative(self.ws.path(folder)).rstrip("/")
            result = [record for record in result if record["current_path"].startswith(normalized + "/")]
        if document_ids is not None:
            selected = set(document_ids)
            result = [record for record in result if record["document_id"] in selected]
        return result

    def write_l0(self):
        docs = self.documents()
        result = {"corpus_id": self.corpus_id, "schema_version": 1, "folders": sorted({d["category"] for d in docs}),
                  "documents": [{key: d[key] for key in ("document_id", "current_path", "title", "content_hash", "category", "fragment_count")} for d in docs]}
        reports = self.reports()
        result.update(reports=reports, latest_report=reports[-1]["document_id"] if reports else None)
        path = self.ws.path(f".corpus/{self.corpus_id}_l0.json")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
        return result

    def reports(self):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT record FROM corpus_reports WHERE corpus=? ORDER BY period,id", (self.corpus_id,))]

    def read_report(self, document_id, offset=0, length=3000):
        if offset < 0 or not 1 <= length <= 3000:
            raise ValueError("Use a nonnegative offset and length 1–3000")
        record = next((r for r in self.reports() if r["document_id"] == document_id), None)
        if not record:
            raise ValueError("Unknown L0 report ID")
        raw = self.ws.path(record["current_path"]).read_bytes()
        if digest(raw) != record["content_hash"]:
            raise ValueError("Published report hash changed")
        text = raw.decode("utf-8")
        return {**record, "text": text[offset:offset+length], "offset": offset,
                "next_offset": offset+length if offset+length < len(text) else None}

    def l0(self, folder="", cursor=None, page_size=5, document_ids=None):
        records = [{k: d[k] for k in ("document_id", "title", "current_path", "category", "content_hash", "fragment_count")} for d in self.documents(folder, document_ids)]
        return paginate(records, cursor, page_size, digest(json.dumps([self.corpus_id, "l0", folder, sorted(document_ids) if document_ids is not None else None]).encode()))

    def l1(self, document_id, cursor=None, page_size=4):
        records = self.documents(document_ids=[document_id])
        if not records:
            raise ValueError("Unknown L1 document ID in this corpus.")
        record = records[0]
        page = paginate(record["sections"], cursor, page_size, digest((document_id + ":sections").encode()))
        return {key: record[key] for key in ("document_id", "title", "description", "summary", "current_path", "content_hash", "fragment_count")} | {"sections": page}

    def fragments(self, document_id):
        if not self.documents(document_ids=[document_id]):
            raise ValueError("Document not in this corpus.")
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT record FROM fragments WHERE doc=? ORDER BY ordinal", (document_id,))]

    def fragment(self, fragment_id):
        with self.connect() as db:
            row = db.execute("SELECT record FROM fragments WHERE id=?", (fragment_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown fragment ID.")
        record = json.loads(row[0])
        if not self.documents(document_ids=[record["document_id"]]):
            raise ValueError("Fragment belongs to another corpus.")
        path = self.ws.path(record["current_path"])
        if digest(path.read_bytes()) != record["content_hash"]:
            raise ValueError("Source hash changed; cannot return stale evidence.")
        lines = path.read_bytes().decode("utf-8").splitlines(keepends=True)
        if "".join(lines[record["start_line"] - 1:record["end_line"]]) != record["text"]:
            raise ValueError("Fragment/source lines differ.")
        return record

    def l2(self, fragment_id, offset=0, length=1200):
        if offset < 0 or not 1 <= length <= 3000:
            raise ValueError("Use a nonnegative character offset and length 1–3000.")
        record = self.fragment(fragment_id)
        text = record.pop("text")
        siblings = self.fragments(record["document_id"])
        index = record["ordinal"]
        return {**record, "text": text[offset:offset + length], "offset": offset,
                "characters": len(text), "next_offset": offset + length if offset + length < len(text) else None,
                "previous_fragment": siblings[index - 1]["fragment_id"] if index else None,
                "next_fragment": siblings[index + 1]["fragment_id"] if index + 1 < len(siblings) else None,
                "l1_document_id": record["document_id"]}

    def range(self, document_id, start_line, end_line):
        if start_line < 1 or end_line < start_line or end_line - start_line >= 200:
            raise ValueError("Choose 1–200 source lines.")
        doc = self.catalog_doc(document_id)
        if not self.documents(document_ids=[document_id]):
            raise ValueError("Document not in corpus.")
        raw = self.ws.path(doc["current_path"]).read_bytes()
        if digest(raw) != doc["content_hash"]:
            raise ValueError("Source version changed.")
        lines = raw.decode("utf-8").splitlines(keepends=True)
        return {"document_id": document_id, "current_path": doc["current_path"], "content_hash": doc["content_hash"],
                "start_line": start_line, "end_line": min(end_line, len(lines)), "text": "".join(lines[start_line - 1:end_line])}

    def close(self):
        self.es.close()
