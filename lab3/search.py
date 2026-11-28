"""Six agent-facing search combinations and unranked complete traversals."""
import json

from lab1.workspace import digest
from .corpus import paginate


class Search:
    def __init__(self, corpus):
        self.corpus = corpus

    def scope(self, folder="", document_ids=None):
        return [doc["document_id"] for doc in self.corpus.documents(folder, document_ids)]

    def fulltext(self, level, query, folder="", limit=5, document_ids=None):
        if not query.strip() or not 1 <= limit <= 20:
            raise ValueError("Use a nonempty query and limit 1–20.")
        ids = self.scope(folder, document_ids)
        if not ids:
            return {"hits": [], "level": level}
        response = self.corpus.es.search(index=self.corpus.index(level), size=limit,
                                        query={"bool": {"filter": [{"terms": {"document_id": ids}}],
                                                        "must": [{"match": {"text": query}}]}}, source_excludes=["embedding"])
        return {"level": level, "hits": [self.hit(item) for item in response["hits"]["hits"]], "ranked": True}

    def vector(self, level, query, folder="", limit=5, document_ids=None):
        if not query.strip() or not 1 <= limit <= 20:
            raise ValueError("Use a nonempty semantic query and limit 1–20.")
        ids = self.scope(folder, document_ids)
        if not ids:
            return {"level": level, "hits": []}
        vector = self.corpus.vectors().query(query)
        response = self.corpus.es.search(index=self.corpus.index(level), size=limit,
                                        query={"script_score": {"query": {"terms": {"document_id": ids}},
                                                                "script": {"source": "cosineSimilarity(params.query_vector, 'embedding') + 1.0",
                                                                           "params": {"query_vector": vector}}}}, source_excludes=["embedding"])
        return {"level": level, "hits": [self.hit(item) for item in response["hits"]["hits"]], "ranked": True}

    def grep(self, level, pattern, folder="", cursor=None, page_size=4, document_ids=None):
        if not pattern or len(pattern) > 300:
            raise ValueError("Use a literal pattern of 1–300 characters.")
        docs = self.corpus.documents(folder, document_ids)
        if level not in ("L1", "L2"):
            raise ValueError("Choose L1 or L2.")
        matches = []
        for doc in docs:
            records = [doc] if level == "L1" else self.corpus.fragments(doc["document_id"])
            for record in records:
                for line_index, line in enumerate(record["text"].splitlines()):
                    if pattern in line:
                        matches.append({"document_id": doc["document_id"], "fragment_id": record.get("fragment_id"),
                                        "current_path": doc["current_path"], "location": "l1_structure" if level == "L1" else "source",
                                        "line": line_index + (1 if level == "L1" else record["start_line"]),
                                        "text": line, "start_page": record.get("start_page", 0)})
        signature = digest(json.dumps([self.corpus.corpus_id, level, pattern, [d["document_id"] for d in docs]]).encode())
        return {"level": level, "literal": True, "ranked": False, **paginate(matches, cursor, page_size, signature)}

    def fulltext_all(self, level, query, document_ids, cursor=None, page_size=4):
        if not 1 <= page_size <= 20 or not query.strip():
            raise ValueError("Use a nonempty query and page size 1–20.")
        # Stable keyword sort, with no relevance ordering or total result cap.
        from .corpus import cursor_decode, cursor_encode
        signature = digest(json.dumps([self.corpus.corpus_id, level, query, sorted(document_ids)]).encode())
        offset = cursor_decode(cursor, signature)
        sort = [{"document_id": "asc"}]
        if level == "L2":
            sort += [{"ordinal": "asc"}, {"fragment_id": "asc"}]
        # search_after is carried separately so deep result pages never use `from`.
        after = None
        if cursor:
            import base64
            after = json.loads(base64.urlsafe_b64decode(cursor)).get("after")
        response = self.corpus.es.search(index=self.corpus.index(level), size=page_size + 1,
                                        query={"bool": {"filter": [{"terms": {"document_id": document_ids}}],
                                                        "must": [{"match": {"text": query}}]}},
                                        sort=sort, search_after=after, source_excludes=["embedding"], track_total_hits=True)
        hits = response["hits"]["hits"]
        more = len(hits) > page_size
        shown = hits[:page_size]
        following = None
        if more:
            import base64
            following = base64.urlsafe_b64encode(json.dumps({"offset": offset + len(shown), "signature": signature,
                                                            "after": shown[-1]["sort"]}).encode()).decode()
        return {"level": level, "ranked": False, "items": [self.hit(hit, truncate=False) for hit in shown],
                "total": response["hits"]["total"]["value"], "next_cursor": following}

    @staticmethod
    def hit(hit, truncate=True):
        record = hit["_source"]
        return {key: record.get(key) for key in ("document_id", "fragment_id", "title", "current_path", "start_line", "end_line", "start_page", "end_page")} | {
            "text": record["text"][:600] if truncate else record["text"], "text_truncated": truncate and len(record["text"]) > 600,
            "score": hit.get("_score"), "read_more": "read_l1(document_id) / read_l2(fragment_id, offset, length)"}
