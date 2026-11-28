import pytest

from lab1.config import PROJECT
from lab3.corpus import Corpus
from lab3.search import Search


@pytest.mark.integration
def test_lab3_real_six_search_methods_and_pagination():
    corpus = Corpus(PROJECT / "workspace")
    try:
        docs = corpus.documents()
        if len(docs) < 40 or not corpus.es.ping():
            pytest.skip("Run the Lab 3 corpus ingestion with local Elasticsearch first.")
        expected = next(doc for doc in docs if doc["original_path"].endswith("note_17.md"))
        search = Search(corpus)
        for level in ("L1", "L2"):
            assert any(hit["document_id"] == expected["document_id"] for hit in search.fulltext(level, "TXN-042")["hits"])
            assert any(hit["document_id"] == expected["document_id"] for hit in search.grep(level, "TXN-042")["items"])
            assert any("storage" in hit["current_path"] for hit in search.vector(level, "recover a conversation after a worker dies", limit=10)["hits"])
        cursor, matches = None, []
        while True:
            page = search.grep("L2", "LIMIT-", folder="data/lab3/audit", cursor=cursor, page_size=2)
            matches += page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert len(matches) == 24
    finally:
        corpus.close()
