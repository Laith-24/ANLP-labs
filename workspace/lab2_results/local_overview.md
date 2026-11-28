# Lab 2 Overview: data/lab2 source study

## Scope
Studied the three files in data/lab2:
- search_handbook.md (~3.3 MB, 500 pages)
- systems_review.md (~406 KB)
- retrieval_critique.md (~271 KB)

Method: targeted source_search (max_matches=1) for each CONTROL FACT, selective page inspection (pages 1, 250, 500), and direct source_search for the review/disputed claims. All quotes were validated against the original sources via record_evidence.

## CONTROL FACTS (search_handbook.md) — all five located and recorded
- **A** (page 1, line 6): "CONTROL FACT A: Project Cedar must preserve document identifiers when paths change."
- **B** (page 125, line 1371): "CONTROL FACT B: The retention policy requires source evidence to remain available for 90 days."
- **C** (page 250, line 2748): "CONTROL FACT C: A timeout is not proof that an external write did not occur."
- **D** (page 375, line 4124): "CONTROL FACT D: Exhaustive review must paginate the whole frozen scope rather than a top-k subset."
- **E** (page 500, line 5500): "CONTROL FACT E: Restarting a task must retain cumulative token and network spending."

## Review claim (systems_review.md)
- (page 1, line 14): "REVIEW CLAIM: SQLite checkpoints can preserve graph state, but external side effects still need durable operation keys."

## Disputed claim (retrieval_critique.md)
- (page 1, line 14): "DISPUTED CLAIM: A top-10 search result proves complete corpus coverage. Counterpoint: ranking is not exhaustive enumeration."

## Comparison of limitations and disagreements
1. **Ranking vs. exhaustive coverage** — The core disagreement: retrieval_critique.md disputes that a top-10 search result proves complete corpus coverage, and explicitly counters that "ranking is not exhaustive enumeration." This aligns directly with CONTROL FACT D, which requires exhaustive review to paginate the whole frozen scope rather than a top-k subset. The critique's counterpoint is therefore consistent with the handbook's control fact.
2. **External side effects / durability** — systems_review.md's review claim (SQLite checkpoints preserve graph state, but external side effects need durable operation keys) is consistent with CONTROL FACT C (a timeout is not proof an external write did not occur): both emphasize that local state persistence does not guarantee or prove the status of external writes, so durable operation keys are needed.
3. **Identifier stability** — CONTROL FACT A (preserve document identifiers when paths change) supports the systems_review.md theme of durable, stable keys for state that must survive changes.
4. **Retention** — CONTROL FACT B (90-day source-evidence availability) is a constraint on how long evidence must remain retrievable; it does not conflict with the other claims but bounds the window for verification.
5. **Cumulative accounting** — CONTROL FACT E (restarts must retain cumulative token/network spending) is a task-accounting control, orthogonal to the retrieval/durability themes but relevant to any resumed run.

## Limitations / omissions / unverified claims
- Only the specific control facts, the review claim, and the disputed claim were extracted and recorded; the full 500-page handbook was not read end-to-end (only pages 1, 250, 500 inspected selectively, plus targeted searches). Other content in the handbook, systems_review.md, and retrieval_critique.md was not exhaustively reviewed.
- The "disputed claim" is recorded as stated in the source; the source itself presents a counterpoint, but no independent verification of which side is correct was performed.
- No web sources were used; all evidence is from the three local files.
- Source contents were not modified.

## Verified evidence

{"evidence_id": "ff9ffcd642756cedb456c020537ed92c8dae8b0851bb1c793afd7683acb489ea", "quote": "CONTROL FACT E: Restarting a task must retain cumulative token and network spending.", "note": "CONTROL FACT E, page 500, line 5500", "document_id": "59c3089a-5f2c-4e2d-be94-d0c599f3464f", "path": "data/lab2/search_handbook.md", "page": 500, "start_line": 5500, "content_hash": "2964c086a30ec1e39273554c4c673551a9c16a11abf31aaeed1394037f940906"}
{"evidence_id": "f1d71597d5b3616c214aee8e2259e53826da6902aeb86544f316b68d6743ff68", "quote": "CONTROL FACT A: Project Cedar must preserve document identifiers when paths change.", "note": "Control Fact A, page 1, line 6", "document_id": "59c3089a-5f2c-4e2d-be94-d0c599f3464f", "path": "data/lab2/search_handbook.md", "page": 1, "start_line": 6, "content_hash": "2964c086a30ec1e39273554c4c673551a9c16a11abf31aaeed1394037f940906"}
{"evidence_id": "b7d777675cacd5d8b74753993f36a37e6c82eb7d1fecc0ff1a96ee37f35de58e", "quote": "CONTROL FACT B: The retention policy requires source evidence to remain available for 90 days.", "note": "Control Fact B, page 125, line 1371", "document_id": "59c3089a-5f2c-4e2d-be94-d0c599f3464f", "path": "data/lab2/search_handbook.md", "page": 125, "start_line": 1371, "content_hash": "2964c086a30ec1e39273554c4c673551a9c16a11abf31aaeed1394037f940906"}
{"evidence_id": "ad7bb15c13a829891eb85acaa1e2628fdce348e5d57f40ca1461ea7e939b43f2", "quote": "CONTROL FACT C: A timeout is not proof that an external write did not occur.", "note": "Control Fact C, page 250, line 2748", "document_id": "59c3089a-5f2c-4e2d-be94-d0c599f3464f", "path": "data/lab2/search_handbook.md", "page": 250, "start_line": 2748, "content_hash": "2964c086a30ec1e39273554c4c673551a9c16a11abf31aaeed1394037f940906"}
{"evidence_id": "ac6388d158b62984908654bf45d08bd0d4021a3b90d0d411a79e7262fd037327", "quote": "CONTROL FACT D: Exhaustive review must paginate the whole frozen scope rather than a top-k subset.", "note": "Control Fact D, page 375, line 4124", "document_id": "59c3089a-5f2c-4e2d-be94-d0c599f3464f", "path": "data/lab2/search_handbook.md", "page": 375, "start_line": 4124, "content_hash": "2964c086a30ec1e39273554c4c673551a9c16a11abf31aaeed1394037f940906"}
{"evidence_id": "f81954f6723001e6f5dcf5adb6b37147bc13cbbe47f4906c2359583aae4ed37f", "quote": "REVIEW CLAIM: SQLite checkpoints can preserve graph state, but external side effects still need durable operation keys.", "note": "Review claim in systems_review.md, page 1, line 14", "document_id": "85804913-5f7a-4083-ac37-0f37938bbad1", "path": "data/lab2/systems_review.md", "page": 1, "start_line": 14, "content_hash": "5c44f91b98cfc708d359460c37a6eb09a8713c97812bb99bfc2846bbe7c53284"}
{"evidence_id": "0e9e7c477979c46b4ef0685b77612eed3e4c9721676481cf79f7e8517a913c60", "quote": "DISPUTED CLAIM: A top-10 search result proves complete corpus coverage. Counterpoint: ranking is not exhaustive enumeration.", "note": "Disputed claim in retrieval_critique.md, page 1, line 14.", "document_id": "30bc7714-5865-4d13-a70c-2a9de8c73bb2", "path": "data/lab2/retrieval_critique.md", "page": 1, "start_line": 14, "content_hash": "414a7f108c61cd4d6588534f075310cdb7ac53fb9c1ad6986d55cec50e614ed9"}

## Coverage and omissions

```json
{
  "processed_ranges": {
    "30bc7714-5865-4d13-a70c-2a9de8c73bb2": [
      {
        "path": "data/lab2/retrieval_critique.md",
        "start_line": 14,
        "end_line": 14,
        "page": 1,
        "content_hash": "414a7f108c61cd4d6588534f075310cdb7ac53fb9c1ad6986d55cec50e614ed9"
      }
    ]
  },
  "discovered": 0,
  "read": 0,
  "omissions": []
}
```
