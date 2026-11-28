"""Confined filesystem operations and a stable, atomic document catalog."""
import hashlib
import json
import os
import uuid
from pathlib import Path

from filelock import FileLock

MAX_FILE_BYTES = 20 * 1024
MAX_TEXT = 8000


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def ok(**data) -> dict:
    return {"ok": True, "data": data, "error": None}


def fail(exc: Exception) -> dict:
    # Do not expose absolute host paths or provider credentials.
    known = (ValueError, FileNotFoundError, FileExistsError, PermissionError, UnicodeError)
    message = str(exc) if isinstance(exc, known) else type(exc).__name__
    return {"ok": False, "data": None, "error": {"type": type(exc).__name__, "message": message}}


class Workspace:
    def __init__(self, root: Path, incoming_roots=None, allow_large_moves=False):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.incoming_roots = list(incoming_roots or ["input"])
        self.allow_large_moves = allow_large_moves
        for incoming in self.incoming_roots:
            self.path(incoming)
        self.lock = FileLock(str(self.path(".catalog.lock")), timeout=40)
        for folder in ("input", "data"):
            self.path(folder).mkdir(exist_ok=True)

    def path(self, value: str) -> Path:
        candidate = Path(value)
        if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or ":" in value:
            raise PermissionError("Use workspace-relative paths without '..' or drive prefixes.")
        resolved = (self.root / candidate).resolve()
        if not resolved.is_relative_to(self.root):
            raise PermissionError("Path or symlink escapes workspace.")
        return resolved

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def read_text(self, value: str) -> str:
        path = self.path(value)
        if not path.is_file():
            raise FileNotFoundError(f"No file: {value}")
        if path.stat().st_size > MAX_FILE_BYTES and path.name != "catalog.json":
            raise ValueError("Document exceeds the 20 KiB lab limit.")
        return path.read_text(encoding="utf-8")

    def catalog(self) -> dict:
        path = self.path("catalog.json")
        if not path.exists():
            return {"schema_version": 1, "documents": []}
        return json.loads(path.read_text(encoding="utf-8"))

    def save_catalog(self, catalog: dict):
        target = self.path("catalog.json")
        temp = self.path("catalog.json.tmp")
        temp.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, target)

    def document(self, document_id: str) -> dict:
        for doc in self.catalog()["documents"]:
            if doc["document_id"] == document_id:
                return doc
        raise ValueError("Unknown document_id; organize the document first.")

    def set_status(self, document_id: str, status: str, **extra):
        with self.lock:
            catalog = self.catalog()
            for doc in catalog["documents"]:
                if doc["document_id"] == document_id:
                    doc.update(indexing_status=status, **extra)
                    self.save_catalog(catalog)
                    return
            raise ValueError("Unknown document_id.")

    def cat(self, path: str) -> dict:
        text = self.read_text(path)
        return ok(path=self.relative(self.path(path)), text=text[:MAX_TEXT], truncated=len(text) > MAX_TEXT)

    def lines(self, path: str, n: int, tail: bool = False) -> dict:
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 200:
            raise ValueError("n must be an integer from 1 to 200.")
        lines = self.read_text(path).splitlines()
        selected = lines[-n:] if tail else lines[:n]
        text = "\n".join(selected)
        start = max(1, len(lines) - n + 1) if tail else 1
        return ok(path=path, text=text[:MAX_TEXT], start_line=start, truncated=len(text) > MAX_TEXT)

    def ls(self, path: str) -> dict:
        folder = self.path(path)
        if not folder.is_dir():
            raise FileNotFoundError(f"No directory: {path}")
        entries = []
        children = sorted(folder.iterdir(), key=lambda p: (p.name.casefold(), p.name))
        for child in children[:200]:
            try:
                resolved = self.path(self.relative(child))
                entries.append({"name": child.name, "type": "directory" if resolved.is_dir() else "file",
                                "size": resolved.stat().st_size if resolved.is_file() else None})
            except PermissionError:
                entries.append({"name": child.name, "type": "blocked_symlink", "size": None})
        return ok(path=path, entries=entries, truncated=len(children) > 200)

    def grep(self, pattern: str, path: str, recursive: bool, max_matches: int) -> dict:
        if not pattern or len(pattern) > 500:
            raise ValueError("pattern must contain 1–500 characters.")
        if isinstance(max_matches, bool) or not isinstance(max_matches, int) or not 1 <= max_matches <= 50:
            raise ValueError("max_matches must be from 1 to 50.")
        start = self.path(path)
        if not start.exists():
            raise FileNotFoundError(f"No file or directory: {path}")
        # Never follow directory symlinks; validate each candidate independently.
        files = [start] if start.is_file() else sorted(start.rglob("*") if recursive else start.iterdir())
        matches, skipped = [], []
        for file in files:
            relative = self.relative(file)
            try:
                file = self.path(relative)
                if not file.is_file():
                    continue
                text = self.read_text(relative)
            except (PermissionError, ValueError, UnicodeError) as exc:
                if len(skipped) < 10:
                    skipped.append({"path": relative, "reason": str(exc)})
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern in line:
                    if len(matches) == max_matches:
                        return ok(matches=matches, has_more=True, skipped=skipped)
                    matches.append({"path": relative, "line": number, "text": line[:500], "truncated": len(line) > 500})
        return ok(matches=matches, has_more=False, skipped=skipped)

    def write(self, path: str, content: str, mode: str) -> dict:
        if mode not in ("overwrite", "append"):
            raise ValueError("mode must be overwrite or append.")
        target = self.path(path)
        if target == self.root or target.name.startswith("catalog.json") or target.name == ".catalog.lock":
            raise PermissionError("The catalog is managed automatically by move/index tools.")
        if "input" in target.relative_to(self.root).parts[:1] or (target.exists() and target.is_relative_to(self.path("data"))):
            raise PermissionError("Do not rewrite source documents. Use move to organize them.")
        previous = target.stat().st_size if target.exists() and mode == "append" else 0
        if previous + len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("Artifact exceeds the 20 KiB limit.")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a" if mode == "append" else "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return ok(path=path, mode=mode, size=target.stat().st_size)

    def move(self, source: str, destination: str) -> dict:
        with self.lock:
            src, dst = self.path(source), self.path(destination)
            if not any(src.is_relative_to(self.path(folder)) for folder in (*self.incoming_roots, "data")):
                raise PermissionError("Source must be inside input or data.")
            if not dst.is_relative_to(self.path("data")) or dst == self.path("data"):
                raise PermissionError("Destination must be a file inside data.")
            if not src.is_file():
                raise FileNotFoundError(f"No file: {source}")
            if dst.exists():
                raise FileExistsError(f"Destination exists: {destination}; choose a different filename.")
            catalog = self.catalog()
            doc = next((d for d in catalog["documents"] if d["current_path"] == self.relative(src)), None)
            if dst.suffix.lower() not in (".txt", ".md"):
                raise ValueError("Destination must include a TXT or Markdown filename, not just a folder")
            if src.suffix.lower() not in (".txt", ".md") and not (doc and Path(doc["original_path"]).suffix.lower() in (".txt", ".md")):
                raise ValueError("Only TXT and Markdown documents are supported.")
            if self.allow_large_moves:
                if src.stat().st_size > 8 * 1024 * 1024:
                    raise ValueError("Source exceeds the configured 8 MiB large-document ingestion limit.")
                text = src.read_bytes().decode("utf-8")
            else:
                text = self.read_text(source)
            raw = src.read_bytes()
            if doc and digest(raw) != doc["content_hash"]:
                raise ValueError("Source contents changed; version replacement is outside Lab 1.")
            if doc is None:
                doc = {"document_id": str(uuid.uuid4()), "original_path": self.relative(src),
                       "content_hash": digest(raw), "indexing_status": "not_indexed",
                       "title": next((line.lstrip("# ").strip()[:160] for line in text.splitlines() if line.strip()), src.stem),
                       "excerpt_ids": []}
                catalog["documents"].append(doc)
            old_doc = dict(doc)
            doc.update(current_path=self.relative(dst), category=self.relative(dst.parent).removeprefix("data/"))
            if doc["excerpt_ids"]:
                doc["indexing_status"] = "pending_sync"
            if not text.strip():
                doc.update(indexing_status="empty", indexing_note="Empty file retained; no excerpts to index.")
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Windows rename refuses existing targets; no copy/delete substitute.
            # On POSIX use a reservation to prevent overwriting a racing destination.
            if os.name == "nt":
                src.rename(dst)
            else:
                fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                try:
                    os.replace(src, dst)
                except Exception:
                    dst.unlink(missing_ok=True)
                    raise
            try:
                self.save_catalog(catalog)
            except Exception:
                dst.rename(src)
                raise
            return ok(source=source, destination=destination, document=dict(doc),
                      index_sync_required=bool(old_doc["excerpt_ids"]))
