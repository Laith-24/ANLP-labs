"""Frozen finite scopes and durable all-fragment coverage, without ranking."""
import json

from lab1.workspace import digest


class Scans:
    def __init__(self, corpus):
        self.corpus = corpus

    def freeze(self, task_id, request, folder="", document_ids=None):
        with self.corpus.lock:
            with self.corpus.connect() as db:
                existing = db.execute("SELECT * FROM scans WHERE task=?", (task_id,)).fetchone()
                if existing:
                    return self.status(task_id)
                documents = self.corpus.documents(folder, document_ids)
                if not documents:
                    raise ValueError("Exhaustive scope is empty.")
                scope = [{"document_id": d["document_id"], "path": d["current_path"], "hash": d["content_hash"],
                          "fragments": [f["fragment_id"] for f in self.corpus.fragments(d["document_id"])]} for d in documents]
                db.execute("INSERT INTO scans(task,corpus,request,scope) VALUES(?,?,?,?)",
                           (task_id, self.corpus.corpus_id, request, json.dumps(scope)))
                for document in scope:
                    for fragment_id in document["fragments"]:
                        db.execute("INSERT INTO visited VALUES(?,?,?,NULL)", (task_id, fragment_id, "pending"))
        return self.status(task_id)

    def record(self, task_id):
        with self.corpus.connect() as db:
            row = db.execute("SELECT * FROM scans WHERE task=? AND corpus=?", (task_id, self.corpus.corpus_id)).fetchone()
        if not row:
            raise ValueError("Unknown frozen scan.")
        return dict(row)

    def configure(self, task_id, literal_pattern=None):
        if literal_pattern is not None and (not literal_pattern or len(literal_pattern) > 200):
            raise ValueError("Use a literal pattern of 1–200 characters, or null for semantic assessment.")
        scan = self.record(task_id)
        if scan["configured"] and scan["pattern"] != literal_pattern:
            raise ValueError("The scan's literal verification predicate is frozen.")
        with self.corpus.connect() as db:
            db.execute("UPDATE scans SET pattern=?,configured=1 WHERE task=?", (literal_pattern, task_id))
        return self.status(task_id)

    def status(self, task_id):
        scan = self.record(task_id)
        scope = json.loads(scan["scope"])
        with self.corpus.connect() as db:
            visits = {row["fragment"]: row["status"] for row in db.execute("SELECT fragment,status FROM visited WHERE task=?", (task_id,))}
            assessments = [json.loads(row[0]) for row in db.execute("SELECT assessment FROM visited WHERE task=? AND status='done' ORDER BY fragment", (task_id,))]
        covered = [d["document_id"] for d in scope if all(visits.get(f) == "done" for f in d["fragments"])]
        pending = [f for d in scope for f in d["fragments"] if visits.get(f) != "done"]
        issued = [f for d in scope for f in d["fragments"] if visits.get(f) == "issued"]
        findings = [finding for assessment in assessments for finding in assessment.get("findings", [])]
        return {"task_id": task_id, "request": scan["request"], "configured": bool(scan["configured"]), "literal_pattern": scan["pattern"],
                "scope": scope, "documents_total": len(scope), "documents_checked": len(covered),
                "fragments_total": len(visits), "fragments_checked": len(visits) - len(pending),
                "pending_fragments": pending, "issued_fragments": issued, "complete": not pending,
                "findings": findings, "ranked": False}

    def next(self, task_id, page_size=4):
        if not 1 <= page_size <= 4:
            raise ValueError("Scan page size is 1–4, never a total scan cap.")
        with self.corpus.lock:
            state = self.status(task_id)
            if not state["configured"]:
                raise ValueError("Interpret the natural-language request with configure_scan first.")
            ids = state["issued_fragments"] or state["pending_fragments"][:page_size]
            records = [self.corpus.fragment(fragment_id) for fragment_id in ids]
            with self.corpus.connect() as db:
                for fragment_id in ids:
                    db.execute("UPDATE visited SET status='issued' WHERE task=? AND fragment=? AND status!='done'", (task_id, fragment_id))
        compact = [{key: record[key] for key in ("fragment_id", "document_id", "current_path", "start_line", "end_line", "text")} for record in records]
        return {"items": compact, "served_full_text": True, "literal_pattern": state["literal_pattern"],
                "remaining": len(state["pending_fragments"]), "complete": not ids,
                "instruction": "Assess every issued fragment; L1 summaries cannot exclude source text."}

    def assess(self, task_id, assessments):
        with self.corpus.lock:
            state = self.status(task_id)
            issued = set(state["issued_fragments"])
            if {item["fragment_id"] for item in assessments} != issued or len(assessments) != len(issued):
                raise ValueError("Assess exactly every issued fragment once: " + json.dumps(sorted(issued)))
            verified = []
            for assessment in assessments:
                fragment = self.corpus.fragment(assessment["fragment_id"])
                if len(assessment.get("comment", "").strip()) < 8:
                    raise ValueError("Each fragment needs a substantive assessment, including no-match fragments.")
                findings = []
                for finding in assessment.get("findings", []):
                    quote = finding["quote"]
                    if not quote.strip() or quote not in fragment["text"]:
                        raise ValueError("Finding quote must exactly match the full original fragment.")
                    findings.append({**finding, "fragment_id": fragment["fragment_id"], "document_id": fragment["document_id"],
                                     "current_path": fragment["current_path"], "start_line": fragment["start_line"] + fragment["text"].split(quote)[0].count("\n"),
                                     "end_line": fragment["start_line"] + fragment["text"].split(quote)[0].count("\n") + quote.rstrip("\n").count("\n")})
                if state["literal_pattern"]:
                    required = [line for line in fragment["text"].splitlines() if state["literal_pattern"] in line]
                    if any(not any(line in f["quote"] for f in findings) for line in required):
                        raise ValueError("A source line matching the frozen literal predicate was omitted; recheck the whole issued batch.")
                verified.append({**assessment, "findings": findings})
            with self.corpus.connect() as db:
                for assessment in verified:
                    db.execute("UPDATE visited SET status='done',assessment=? WHERE task=? AND fragment=?",
                               (json.dumps(assessment), task_id, assessment["fragment_id"]))
        result = self.status(task_id)
        return {key: result[key] for key in ("documents_total", "documents_checked", "fragments_total", "fragments_checked", "complete")}
