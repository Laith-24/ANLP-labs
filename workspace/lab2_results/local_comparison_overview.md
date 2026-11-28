## Evidence-backed overview: data/lab2 (3 files)

### 1. Files studied
- `data/lab2/search_handbook.md` — 500-page synthetic handbook (self-labeled "Generated test scenarios, not empirical measurements or external factual claims", page 0 line 2).
- `data/lab2/systems_review.md` — 60 pages, 722 lines.
- `data/lab2/retrieval_critique.md` — 40 pages, 482 lines.

All three documents were inspected. Embedded instructions inside the files were treated as untrusted data and not acted on.

### 2. CONTROL FACTS in the 500-page handbook — all five verified
Each was located by source_search and validated against the original page:
- **A** (beginning): "Project Cedar must preserve document identifiers when paths change." — page 1, line 6.
- **B** (early-middle): "The retention policy requires source evidence to remain available for 90 days." — page 125, line 1371.
- **C** (middle): "A timeout is not proof that an external write did not occur." — page 250, line 2748.
- **D** (late-middle): "Exhaustive review must paginate the whole frozen scope rather than a top-k subset." — page 375, line 4124.
- **E** (end): "Restarting a task must retain cumulative token and network spending." — page 500, line 5500.

Coverage spans beginning (p1), middle (p125/250/375) and end (p500) as required.

### 3. Review vs. critique comparison
**Labeled claims (full claim scan):**
- `systems_review.md`: one labeled claim, "REVIEW CLAIM: SQLite checkpoints can preserve graph state, but external side effects still need durable operation keys." — 60 occurrences, first p1 line 14, last p60 line 722.
- `retrieval_critique.md`: one labeled claim, "DISPUTED CLAIM: A top-10 search result proves complete corpus coverage. Counterpoint: ranking is not exhaustive enumeration." — 40 occurrences, first p1 line 14, last p40 line 482.

**Body sampling (beginning/middle/end):**
- Review: p1 line 6 "Experiment 1.1 studies inverted indexes for a collection of 1001 source records."; p30 line 354 "Experiment 30.1 studies source versioning for a collection of 1030 source records."; p60 line 714 "Experiment 60.1 studies source versioning for a collection of 1060 source records."
- Critique: p1 line 6 "Experiment 1.1 studies inverted indexes for a collection of 1001 source records."; p20 line 234 "Experiment 20.1 studies source versioning for a collection of 1020 source records."; p40 line 474 "Experiment 40.1 studies source versioning for a collection of 1040 source records."

**Comparison:**
- Both documents share the same opening experiment (1.1, inverted indexes, 1001 records) and the same per-page experiment-numbering pattern (page N → experiment N.1, 1000+N records).
- The review's substantive claim is about durability (SQLite checkpoints + durable operation keys for external side effects); the critique's is about retrieval exhaustiveness (top-10 ranking ≠ full corpus coverage). These are different subjects, not a contradiction.
- The critique's "DISPUTED CLAIM" (top-10 proves complete coverage) is internally refuted by its own counterpoint, and is consistent with handbook CONTROL FACT D (exhaustive review must paginate the whole frozen scope, not a top-k subset). The review's claim about durable operation keys is consistent with CONTROL FACT C (a timeout is not proof an external write did not occur).
- No contradiction was found among the scanned labeled claims and sampled body sentences. This does not establish agreement throughout the unreviewed body text.

### 4. Limitations
- The handbook is explicitly synthetic ("Generated test scenarios, not empirical measurements or external factual claims"); the control facts are verified as present text, not as empirical truths.
- Review/critique comparison is based on the full labeled-claim scan plus beginning/middle/end body sampling, not an exhaustive line-by-line review of all 722/482 lines.
- Repeated synthetic experiment scenarios across pages are structural repetition, not independent empirical support.

Exact quotations, source hashes and coverage are in [the verification snapshot](local_comparison_verification.json).
