"""Pinned local semantic encoder; model artifacts are fingerprinted before use."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path

MODEL = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384


class Embeddings:
    def __init__(self, root: Path, download=False):
        from fastembed import TextEmbedding
        self.root = root.resolve()
        self.cache = self.root / ".corpus" / "model_cache"
        self.lock = self.root / ".corpus" / "embedding_lock.json"
        self.cache.mkdir(parents=True, exist_ok=True)
        if not download and not self.lock.exists():
            raise ValueError("Prepare embeddings with python -m lab3.cli prepare-embeddings before ingestion.")
        self.model = TextEmbedding(model_name=MODEL, cache_dir=str(self.cache), threads=2,
                                   local_files_only=not download)
        fingerprint = {}
        for path in sorted(self.cache.rglob("*")):
            if path.is_file() and path.suffix in (".onnx", ".json", ".txt") and ".cache" not in path.parts:
                with path.open("rb") as source:
                    fingerprint[path.relative_to(self.cache).as_posix()] = hashlib.file_digest(source, "sha256").hexdigest()
        metadata = {"model": MODEL, "dimensions": DIMENSIONS, "fastembed": "0.7.3",
                    "similarity": "cosine", "max_length": 512, "files": fingerprint}
        if not fingerprint:
            raise ValueError("No model files found to fingerprint.")
        if self.lock.exists() and json.loads(self.lock.read_text()) != metadata:
            raise ValueError("Embedding model fingerprints differ from the saved lock.")
        if download:
            self.lock.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    def passages(self, texts):
        return [vector.tolist() for vector in self.model.passage_embed(texts, batch_size=32)]

    def query(self, text):
        return next(iter(self.model.query_embed(text))).tolist()


@lru_cache(maxsize=2)
def encoder(root: str):
    return Embeddings(Path(root))
