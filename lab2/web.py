"""Search discovery and metered, cached HTTP with explicit redirect accounting."""
import asyncio
import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from lab1.tools import PageText
from .state import Limits, StopTask


def canonical(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use an HTTP(S) URL without credentials.")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", parsed.query, ""))


def evidence_candidates(text):
    chunks = [chunk.strip() for chunk in re.split(r"(?<=[.!?])\s+|\n{2,}", text)]
    useful = [chunk[:400] for chunk in chunks if len(chunk) >= 70
              and re.search(r"database|persist|storage|durab|checkpoint|memory|transaction|recover", chunk, re.I)
              and not re.search(r"cookie|sign in|copyright", chunk, re.I)]
    return useful[:2]


class WebResearch:
    def __init__(self, db, task_id, trace, fixture=None):
        self.db, self.task_id, self.trace, self.fixture = db, task_id, trace, fixture

    def discover(self, results, query):
        def change(row):
            row["state"]["queries"].append({"query": query, "results": len(results)})
            queue = row["state"]["queue"]
            for result in results:
                try:
                    url = canonical(result["url"])
                except ValueError:
                    continue
                if url not in queue:
                    queue[url] = {"url": url, "title": result.get("title", ""), "snippet": result.get("snippet", "")[:400],
                                  "discovered_by": query, "status": "pending", "reason": "Not selected yet"}
        self.db.update(self.task_id, change)

    async def search(self, query):
        if not 3 <= len(query) <= 300:
            raise ValueError("Search query must be 3–300 characters.")
        limits = Limits(**self.db.check(self.task_id)["limits"])
        results = None
        for attempt in range(limits.retries + 1):
            self.db.charge(self.task_id, "search_calls")
            self.trace.emit("search_request", task_id=self.task_id, query=query, attempt=attempt)
            try:
                if self.fixture is not None:
                    results = self.fixture(query)
                else:
                    async with httpx.AsyncClient(timeout=limits.request_timeout, trust_env=False, follow_redirects=False) as client:
                        async with client.stream("GET", "https://www.bing.com/search", params={"format": "rss", "q": query}) as response:
                            response.raise_for_status()
                            raw = bytearray()
                            async for chunk in response.aiter_bytes():
                                raw.extend(chunk)
                                if len(raw) > 256 * 1024:
                                    raise ValueError("Search response exceeds provider size limit.")
                        tree = ET.fromstring(raw)
                        results = [{"title": item.findtext("title") or "", "url": item.findtext("link") or "",
                                    "snippet": item.findtext("description") or ""}
                                   for item in tree.findall("./channel/item")][:10]
                break
            except (httpx.HTTPError, ET.ParseError):
                self.db.charge(self.task_id, "failed_attempts")
                if attempt == limits.retries:
                    raise ValueError("Search provider failed after bounded retries.")
                await asyncio.sleep(0.2 * (2 ** attempt))
        self.discover(results, query)
        saved = self.db.artifact(json.dumps({"query": query, "results": results}, ensure_ascii=False), "search_results")
        return {"query": query, "results": [{"title": item.get("title", "")[:90], "url": item["url"],
                                               "snippet": item.get("snippet", "")[:80]} for item in results[:2]],
                "total_results": len(results), "all_results": saved,
                "queue_size": len(self.db.get(self.task_id)["state"]["queue"]),
                "more": "research_queue(offset) pages the complete deduplicated queue"}

    def select(self, url, reason, reject=False):
        url = canonical(url)
        def change(row):
            queue = row["state"]["queue"]
            if url not in queue:
                raise ValueError("Select a URL discovered by web_search or a fetched page.")
            queue[url].update(status="rejected" if reject else "selected", reason=reason[:500])
        self.db.update(self.task_id, change)
        return {"url": url, "status": "rejected" if reject else "selected"}

    async def fetch(self, url, reason):
        original = canonical(url)
        self.select(original, reason)
        key = "fetch:" + original
        cached = self.db.operation(self.task_id, key)
        if cached and cached["status"] == "done":
            self.db.charge(self.task_id, "cache_hits")
            result = json.loads(cached["result"])
            self._queue_result(original, result)
            return {**result, "cache_hit": True}
        self.db.begin_operation(self.task_id, key)
        self.db.update(self.task_id, lambda row: row["state"]["queue"][original].update(status="running"))
        limits = Limits(**self.db.check(self.task_id)["limits"])
        async with httpx.AsyncClient(timeout=limits.request_timeout, follow_redirects=False, trust_env=False) as client:
            for attempt in range(limits.retries + 1):
                current = original
                try:
                    for redirect in range(6):
                        self.db.charge(self.task_id, "http_requests")
                        self.trace.emit("http_request", task_id=self.task_id, url=current, attempt=attempt, redirect=redirect)
                        async with client.stream("GET", current) as response:
                            if response.is_redirect:
                                if redirect == 5 or "location" not in response.headers:
                                    raise ValueError("Redirect limit or missing Location.")
                                current = canonical(urljoin(current, response.headers["location"]))
                                continue
                            response.raise_for_status()
                            mime = response.headers.get("content-type", "").lower()
                            if not any(value in mime for value in ("text/", "application/json", "application/xml")):
                                raise ValueError("Only textual web sources are supported.")
                            raw = bytearray()
                            truncated = False
                            async for chunk in response.aiter_bytes():
                                available = limits.download_bytes - len(raw)
                                raw.extend(chunk[:available])
                                if len(chunk) > available:
                                    truncated = True
                                    break
                            text = raw.decode(response.encoding or "utf-8", errors="replace")
                            if "html" in mime:
                                parser = PageText()
                                parser.feed(text)
                                text = "".join(parser.parts)
                            artifact = self.db.artifact(text, "web_source")
                            result = {"original_url": original, "final_url": current, "status": response.status_code,
                                      "source": artifact, "text": text, "download_truncated": truncated,
                                      "download_bytes": len(raw), "cache_hit": False}
                            self.db.end_operation(self.task_id, key, result)
                            if current != original:
                                alias_key = "fetch:" + current
                                self.db.begin_operation(self.task_id, alias_key)
                                self.db.end_operation(self.task_id, alias_key, {**result, "original_url": current})
                                if current in self.db.get(self.task_id)["state"]["queue"]:
                                    self._queue_result(current, {**result, "original_url": current})
                            self._queue_result(original, result)
                            return result
                except StopTask:
                    raise
                except (httpx.HTTPError, ValueError) as exc:
                    self.db.charge(self.task_id, "failed_attempts")
                    if attempt == limits.retries:
                        self.db.update(self.task_id, lambda row: row["state"]["queue"][original].update(status="error", reason=type(exc).__name__))
                        raise ValueError("Web source failed after bounded retries: " + type(exc).__name__)
                    await asyncio.sleep(0.2 * (2 ** attempt))

    def _queue_result(self, url, result):
        self.db.update(self.task_id, lambda row: row["state"]["queue"][url].update(
            status="done", final_url=result["final_url"], artifact_id=result["source"]["artifact_id"],
            download_truncated=result["download_truncated"]))
