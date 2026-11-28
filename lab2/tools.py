"""Selective source access, evidence and durable wrappers around all Lab 1 tools."""
import asyncio
import hashlib
import json
import re
import uuid

from langchain_core.tools import StructuredTool, tool
from pydantic import Field
from typing import Annotated

from lab1.workspace import digest, fail
from .state import Limits, StopTask

PAGE = re.compile(r"^=== PAGE (\d+) ===$")


class ResearchTools:
    def __init__(self, db, task_id, web, trace):
        self.db, self.task_id, self.web, self.trace = db, task_id, web, trace
        self.ws = db.workspace

    def document(self, path):
        resolved = self.ws.path(path)
        if not resolved.is_relative_to(self.ws.path("data")) or not resolved.is_file():
            raise PermissionError("Research source must be an existing document in data.")
        path = self.ws.relative(resolved)
        with self.ws.lock:
            catalog = self.ws.catalog()
            doc = next((d for d in catalog["documents"] if d["current_path"] == path), None)
            with resolved.open("rb") as source:
                content_hash = hashlib.file_digest(source, "sha256").hexdigest()
            if doc and doc["content_hash"] != content_hash:
                raise ValueError("Source changed; create a new task/version rather than mix evidence.")
            if doc is None:
                with resolved.open(encoding="utf-8") as source:
                    title = source.readline().strip("# \r\n")
                doc = {"document_id": str(uuid.uuid4()), "original_path": path, "current_path": path,
                       "title": title, "category": self.ws.relative(resolved.parent), "content_hash": content_hash,
                       "indexing_status": "not_indexed", "excerpt_ids": []}
                catalog["documents"].append(doc)
                self.ws.save_catalog(catalog)
        return doc

    def remember_range(self, doc, start, end, page):
        def change(row):
            ranges = row["state"]["ranges"].setdefault(doc["document_id"], [])
            record = {"path": doc["current_path"], "start_line": start, "end_line": end, "page": page,
                      "content_hash": doc["content_hash"]}
            if record not in ranges:
                ranges.append(record)
        self.db.update(self.task_id, change)

    def remember_quotes(self, doc, rows, limit=2):
        """Keep bounded exact-source candidates before a large result is offloaded."""
        if self.db.get(self.task_id)["state"]["mode"] != "local":
            return
        selected = []
        for page, line, text in rows:
            quote = text.strip()
            if len(quote) < 8 or quote.startswith(("#", "=== PAGE")) or re.match(r"^Case \d+:", quote):
                continue
            if len(quote) > 600:
                quote = re.split(r"(?<=[.!?])\s+", quote)[0][:600]
            selected.append({"candidate_id": digest(f"{doc['document_id']}:{doc['content_hash']}:{page}:{line}:{quote}".encode()),
                             "source": doc["current_path"], "document_id": doc["document_id"],
                             "content_hash": doc["content_hash"], "page": page, "line": line,
                             "quote": quote, "status": "pending"})
            if len(selected) >= limit:
                break
        def change(row):
            inbox = row["state"].setdefault("local_quotes", {})
            for candidate in selected:
                if candidate["candidate_id"] in inbox:
                    continue
                if len(inbox) >= 128 or sum(item["status"] == "pending" for item in inbox.values()) >= 16:
                    break
                inbox[candidate["candidate_id"]] = candidate
        self.db.update(self.task_id, change)

    def make(self):
        @tool
        def review_source(path: str) -> dict:
            """Scan all labeled CLAIM lines and sample body text at beginning/middle/end. This is targeted comparison coverage, not exhaustive semantic review."""
            doc = self.document(path)
            page, pages, claims, number = 0, {}, {}, 0
            with self.ws.path(path).open(encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    text = line.strip()
                    marker = PAGE.match(text)
                    if marker:
                        page = int(marker[1])
                        pages.setdefault(page, None)
                        continue
                    if re.match(r"^[A-Z][A-Z -]*CLAIM:\s", text):
                        entry = claims.setdefault(text, {"quote": text, "occurrences": 0,
                                                         "first": {"page": page, "line": number}})
                        if len(claims) > 16:
                            raise ValueError("More than 16 distinct labeled claims; use selective source_search instead.")
                        entry["occurrences"] += 1
                        entry["last"] = {"page": page, "line": number}
                    elif page and pages[page] is None and len(text) >= 80 and not text.startswith(("#", "Case ")):
                        pages[page] = (page, number, re.split(r"(?<=[.!?])\s+", text)[0][:600])
            ordered = sorted(pages)
            sampled = sorted({ordered[i] for i in (0, (len(ordered) - 1) // 2, -1)}) if ordered else []
            # Keep the scan bounded; never silently present a truncated inventory as complete.
            rows = [(c["first"]["page"], c["first"]["line"], c["quote"]) for c in claims.values()]
            rows += [pages[p] for p in sampled if pages[p]]
            self.remember_quotes(doc, rows, limit=len(rows))
            review = {"path": doc["current_path"], "document_id": doc["document_id"],
                      "content_hash": doc["content_hash"], "scanned_lines": number,
                      "page_count": len(ordered), "sampled_pages": sampled,
                      "claims": list(claims.values()),
                      "body_samples": [{"page": p, "line": n, "quote": q}
                                       for p, n, q in rows[len(claims):]],
                      "scope": "All labeled claims scanned; body text sampled, not exhaustively reviewed."}
            def change(row):
                row["state"].setdefault("source_reviews", {})[doc["current_path"]] = review
            self.db.update(self.task_id, change)
            return review

        @tool
        def read_range(path: str, start_line: Annotated[int, Field(ge=1)], end_line: Annotated[int, Field(ge=1)]) -> dict:
            """Read at most 200 inclusive source lines; preserves ID/hash/line/page provenance. Large results are offloaded."""
            if end_line < start_line or end_line - start_line >= 200:
                raise ValueError("Select 1–200 inclusive lines.")
            doc = self.document(path)
            selected, page, quotes = [], 0, []
            with self.ws.path(path).open(encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    marker = PAGE.match(line.strip())
                    if marker:
                        page = int(marker[1])
                    if start_line <= number <= end_line:
                        selected.append(line)
                        quotes.append((page, number, line))
                    if number >= end_line:
                        break
            if not selected:
                raise ValueError("Requested range is beyond the end of the document.")
            self.remember_range(doc, start_line, start_line + len(selected) - 1, page)
            self.remember_quotes(doc, quotes)
            return {"document": doc, "start_line": start_line, "end_line": start_line + len(selected) - 1,
                    "page": page, "text": "".join(selected)}

        @tool
        def read_page(path: str, page: Annotated[int, Field(ge=1)]) -> dict:
            """Read one explicit === PAGE n === section, with exact global line references and stable provenance."""
            doc = self.document(path)
            selected, start, end, active, quotes = [], 0, 0, False, []
            with self.ws.path(path).open(encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    marker = PAGE.match(line.strip())
                    if marker:
                        if active:
                            break
                        active = int(marker[1]) == page
                        if active:
                            start = number
                    if active:
                        selected.append(line)
                        end = number
                        quotes.append((page, number, line))
            if not selected:
                raise ValueError("Page marker not found.")
            text = "".join(selected)
            if len(text) > 20000:
                raise ValueError("Page exceeds 20000 characters; use read_range.")
            self.remember_range(doc, start, end, page)
            self.remember_quotes(doc, quotes)
            return {"document": doc, "page": page, "start_line": start, "end_line": end, "text": text}

        @tool
        def source_search(path: str, pattern: str, max_matches: Annotated[int, Field(ge=1, le=50)] = 15) -> dict:
            """Search an entire large source for a literal substring; returns page/line references without reading the whole file into history."""
            doc = self.document(path)
            matches, page, more = [], 0, False
            with self.ws.path(path).open(encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    marker = PAGE.match(line.strip())
                    if marker:
                        page = int(marker[1])
                    if pattern.casefold() in line.casefold():
                        if len(matches) >= max_matches:
                            more = True
                            break
                        matches.append({"page": page, "line": number, "text": line.strip()[:800]})
            self.remember_quotes(doc, [(item["page"], item["line"], item["text"]) for item in matches], limit=8)
            return {"document": doc, "matches": matches, "has_more": more}

        @tool
        def artifact_read(artifact_id: str, offset: Annotated[int, Field(ge=0)] = 0, length: Annotated[int, Field(ge=1, le=1000)] = 500) -> dict:
            """Read another character range from a durable offloaded artifact, including content beyond its initial excerpt."""
            text = self.db.read_artifact(artifact_id)
            result = {"artifact_id": artifact_id, "offset": offset, "text": text[offset:offset + length],
                      "next_offset": min(offset + length, len(text)), "characters": len(text)}
            cap = self.db.get(self.task_id)["limits"]["tool_chars"]
            while len(json.dumps(result, ensure_ascii=False)) > cap and result["text"]:
                result["text"] = result["text"][:-50]
                result["next_offset"] = offset + len(result["text"])
            return result

        @tool
        def artifact_search(artifact_id: str, pattern: str) -> dict:
            """Find a literal substring anywhere in an offloaded artifact; returns offsets for follow-up artifact_read."""
            text = self.db.read_artifact(artifact_id)
            if not pattern:
                raise ValueError("Nonempty pattern required.")
            results, offset = [], 0
            while len(results) < 2:
                position = text.casefold().find(pattern.casefold(), offset)
                if position < 0:
                    break
                results.append({"offset": max(0, position - 80), "text": text[max(0, position - 80):position + 300]})
                offset = position + len(pattern)
            return {"artifact_id": artifact_id, "matches": results}

        @tool
        async def web_search(query: str) -> dict:
            """Independently discover sources for a topic using public Bing RSS search; persists titles/URLs/snippets and query history."""
            return await self.web.search(query)

        @tool
        def select_source(url: str, reason: str, reject: bool = False) -> dict:
            """Select or reject a discovered URL with a reason; preserves queue decisions across restarts."""
            return self.web.select(url, reason, reject)

        @tool
        async def web_fetch(url: str, reason: str = "Relevant discovered source") -> dict:
            """Read a discovered public page, preserving full bounded content in an artifact. Redirects/retries consume HTTP budget; cache hits do not."""
            return await self.web.fetch(url, reason)

        @tool
        def research_queue(offset: Annotated[int, Field(ge=0)] = 0) -> dict:
            """Page through discovered URL titles/URLs/statuses two at a time, without reloading the whole task-state artifact."""
            queue = list(self.db.get(self.task_id)["state"]["queue"].values())
            self.db.update(self.task_id, lambda row: row["state"].update(queue_cursor=max(row["state"].get("queue_cursor", 0), min(offset + 2, len(queue)))))
            return {"total": len(queue), "offset": offset, "next_offset": min(offset + 2, len(queue)),
                    "sources": [{k: item.get(k) for k in ("url", "title", "status", "reason")} for item in queue[offset:offset + 2]]}

        @tool
        def task_status() -> dict:
            """Read durable goal, constraints, progress, processed ranges, evidence, query/URL queue and cumulative usage."""
            row = self.db.get(self.task_id)
            return {key: row[key] for key in ("id", "status", "limits", "usage", "state")}

        @tool
        def record_evidence(source: str, quote: str, note: str, page: int = 0) -> dict:
            """Persist a verifiable exact quote from a local page or fetched web source artifact ID. Never use search snippets as evidence."""
            if not 8 <= len(quote) <= 700:
                raise ValueError("Quote must be 8–700 characters.")
            task = self.db.get(self.task_id)
            queue = task["state"]["queue"]
            web_source = next((entry for entry in queue.values() if entry.get("artifact_id") == source and entry["status"] == "done"), None)
            if web_source:
                text = self.db.read_artifact(source)
                location = {"url": web_source.get("final_url", web_source["url"]), "artifact_id": source,
                            "offset": text.find(quote), "content_hash": digest(text.encode())}
            else:
                doc = self.document(source)
                text_parts, global_lines, current_page = [], [], 0
                with self.ws.path(source).open(encoding="utf-8") as file:
                    for number, line in enumerate(file, 1):
                        marker = PAGE.match(line.strip())
                        if marker:
                            current_page = int(marker[1])
                        if page == 0 or current_page == page:
                            text_parts.append(line)
                            global_lines.append(number)
                text = "".join(text_parts)
                offset = text.find(quote)
                line_index = text[:max(0, offset)].count("\n")
                location = {"document_id": doc["document_id"], "path": doc["current_path"], "page": page,
                            "start_line": global_lines[line_index] if global_lines and line_index < len(global_lines) else 0,
                            "content_hash": doc["content_hash"]}
            if quote not in text:
                raise ValueError("Quote does not exactly match the selected source/page.")
            evidence_id = digest((source + quote).encode())
            evidence = {"evidence_id": evidence_id, "quote": quote, "note": note[:600], **location}
            def change(row):
                if not any(item["evidence_id"] == evidence_id for item in row["state"]["evidence"]):
                    row["state"]["evidence"].append(evidence)
                for candidate in row["state"].get("local_quotes", {}).values():
                    if candidate["source"] == source and candidate["quote"] == quote and candidate["page"] == page:
                        candidate["status"] = "recorded"
            self.db.update(self.task_id, change)
            return evidence

        @tool
        def dismiss_local_quote(candidate_id: str, reason: str) -> dict:
            """Dismiss an irrelevant discovered source quotation with a reason; this does not count as verified evidence."""
            if len(reason.strip()) < 12:
                raise ValueError("Explain why this quotation is irrelevant to the task")
            def change(row):
                candidate = row["state"].get("local_quotes", {}).get(candidate_id)
                if not candidate or candidate["status"] != "pending":
                    raise ValueError("Choose a pending local quotation")
                candidate.update(status="dismissed", reason=reason[:300])
            self.db.update(self.task_id, change)
            return {"candidate_id": candidate_id, "status": "dismissed"}

        @tool
        def save_overview(content: str, operation_key: str = "overview-v1") -> dict:
            """Save an evidence-backed overview once per operation key, including actual scope and omissions. Does not itself mark task completed."""
            key = "report:" + operation_key
            old = self.db.operation(self.task_id, key)
            if old and old["status"] == "done":
                return json.loads(old["result"])
            if old and old["status"] == "running":
                raise StopTask("Uncertain report publication; inspect and resolve operation " + key, "paused")
            task = self.db.get(self.task_id)
            if not task["state"]["evidence"]:
                raise ValueError("Record verified evidence before writing the overview.")
            self.db.begin_operation(self.task_id, key)
            queue = task["state"]["queue"]
            omissions = [{"url": url, "status": item["status"], "reason": item["reason"]}
                         for url, item in queue.items() if item["status"] != "done"]
            scope = {"processed_ranges": task["state"]["ranges"], "discovered": len(queue),
                     "read": sum(item["status"] == "done" for item in queue.values()), "omissions": omissions}
            if task["state"].get("source_reviews"):
                scope["source_reviews"] = task["state"]["source_reviews"]
            # Quote matching validates source text/provenance, not interpretive notes.
            verified = [{k: v for k, v in e.items() if k != "note"} for e in task["state"]["evidence"]]
            report = content + "\n\n## Verified evidence\n\n" + "\n".join(json.dumps(e, ensure_ascii=False) for e in verified)
            report += "\n\n## Coverage and omissions\n\n```json\n" + json.dumps(scope, indent=2) + "\n```\n"
            artifact = self.db.artifact(report, "overview")
            self.db.state(self.task_id, report=artifact)
            self.db.end_operation(self.task_id, key, artifact)
            return artifact

        return [read_range, read_page, source_search, review_source, artifact_read, artifact_search, web_search,
                select_source, web_fetch, research_queue, task_status, record_evidence, dismiss_local_quote, save_overview]

    def wrap(self, original):
        mutating = original.name in ("move", "write", "upsert_excerpts", "sync_document")

        async def invoke(**kwargs):
            arguments = json.loads(json.dumps(kwargs, default=lambda value: value.model_dump(mode="json") if hasattr(value, "model_dump") else str(value)))
            current = self.db.check(self.task_id)
            self.db.charge(self.task_id, "tools")
            if current["state"]["mode"] == "web" and original.name == "web_fetch":
                from .web import canonical
                try:
                    requested = canonical(kwargs.get("url", ""))
                except ValueError as exc:
                    return fail(exc)
                entry = current["state"]["queue"].get(requested)
                verified = {e.get("url") for e in current["state"]["evidence"] if e.get("url")}
                if entry and entry["status"] == "done" and len(verified) < 5:
                    alternatives = [url for url, item in current["state"]["queue"].items() if item["status"] in ("pending", "selected")][:5]
                    return fail(ValueError("This source is already read and cached. Choose a different unread discovered URL: " + json.dumps(alternatives)))
            if current["state"]["mode"] == "web" and len(current["state"]["queries"]) >= 2 and len(current["state"]["queue"]) >= 5:
                if not any(entry["status"] == "done" for entry in current["state"]["queue"].values()) and original.name != "web_fetch":
                    return fail(ValueError("Discovery is sufficient for the first source read. Call web_fetch with a relevant discovered URL and a selection reason."))
            if current["state"]["mode"] == "web" and original.name in ("artifact_read", "artifact_search", "task_status"):
                if not any(entry["status"] == "done" for entry in current["state"]["queue"].values()):
                    return fail(ValueError("Fetch a relevant discovered URL with web_fetch first. Metadata/artifact browsing is not source evidence; research_queue lists URLs."))
            for key in ("path", "source", "destination"):
                value = kwargs.get(key)
                if value and (key != "source" or "/" in value or "\\" in value or value.startswith(".")):
                    try:
                        candidate = self.ws.path(value)
                    except (PermissionError, ValueError) as exc:
                        return fail(exc)
                    if any(candidate.is_relative_to(self.ws.path(folder)) for folder in (".harness", ".corpus", ".automation")):
                        return fail(PermissionError("Harness state/artifacts are accessible only through their dedicated tools."))
            key = original.name + ":" + digest(json.dumps(arguments, sort_keys=True).encode())
            operation = self.db.operation(self.task_id, key) if mutating else None
            if operation and operation["status"] == "done":
                return self.bound(json.loads(operation["result"]), original.name)
            if operation and operation["status"] == "running":
                raise StopTask("Uncertain write operation " + key + "; inspect effects and explicitly resolve before retry", "paused")
            if mutating:
                self.db.begin_operation(self.task_id, key)
            try:
                timeout = (original.metadata or {}).get("timeout_seconds", 45)
                result = await asyncio.wait_for(original.ainvoke(arguments), timeout=timeout)
            except StopTask:
                raise
            except Exception as exc:
                result = fail(exc)
            if mutating:
                if isinstance(result, dict) and result.get("ok") is False:
                    # A known failed action may be retried; uncertain timeouts stay pending.
                    if result.get("error", {}).get("type") != "TimeoutError":
                        with self.db.connect() as connection:
                            connection.execute("DELETE FROM operations WHERE task=? AND key=?", (self.task_id, key))
                else:
                    self.db.end_operation(self.task_id, key, result)
            bounded = self.bound(result, original.name)
            if isinstance(result, dict) and result.get("ok") is False:
                self.db.update(self.task_id, lambda row: row["state"]["errors"].append({"tool": original.name, "error": result.get("error")})
                               if len(row["state"]["errors"]) < 100 else None)
            self.db.update(self.task_id, lambda row: row["state"]["progress"].append({"tool": original.name, "operation": key})
                           if len(row["state"]["progress"]) < 300 else None)
            self.trace.emit("tool_result", task_id=self.task_id, tool=original.name, arguments=arguments, result=bounded)
            return bounded

        def invalid_arguments(exc):
            self.db.charge(self.task_id, "tools")
            result = fail(ValueError("Invalid typed tool arguments."))
            self.trace.emit("tool_validation_error", task_id=self.task_id, tool=original.name, result=result)
            return result
        return StructuredTool.from_function(coroutine=invoke, name=original.name, description=original.description,
                                            args_schema=original.args_schema,
                                            handle_validation_error=invalid_arguments)

    def bound(self, result, tool_name):
        text = json.dumps(result, ensure_ascii=False, default=str)
        limit = self.db.get(self.task_id)["limits"]["tool_chars"]
        if len(text) <= limit:
            return result
        artifact = self.db.artifact(text, "tool_output")
        self.db.update(self.task_id, lambda row: row["state"]["artifacts"].append(artifact)
                       if artifact not in row["state"]["artifacts"] else None)
        envelope = {"ok": result.get("ok", True) if isinstance(result, dict) else True, "offloaded": True, **artifact,
                    "read_more": "artifact_read(artifact_id, offset, length); artifact_search(artifact_id, pattern)",
                    "excerpt": text[:max(80, limit - 450)]}
        while envelope["excerpt"] and len(json.dumps(envelope, ensure_ascii=False)) > limit:
            envelope["excerpt"] = envelope["excerpt"][:-80]
        if len(json.dumps(envelope, ensure_ascii=False)) > limit:
            raise StopTask("Output reference itself cannot fit tool limit", "paused")
        self.trace.emit("offloaded", task_id=self.task_id, tool=tool_name, artifact_id=artifact["artifact_id"], characters=len(text))
        return envelope
