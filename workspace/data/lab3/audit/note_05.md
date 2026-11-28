# Retention audit case 05
A frozen retention review must inspect every source part before claiming full coverage.
This is an original synthetic technical case, not a measured production benchmark. Case reference CASE-005.

## Purpose
A frozen retention review must inspect every source part before claiming full coverage.

## Failure boundary
LIMIT-A05-2: case 05 requires checking source section 2; a first-page or top-ranked sample cannot establish complete coverage.

## Stable identity
Document identity is a persisted UUID; moving the path must preserve that identity and the source byte hash.

## Recovery
Resume from durable checkpoints and reconcile operation keys before retrying an uncertain external write.

## Resource policy
LIMIT-A05-5: case 05 requires checking source section 5; a first-page or top-ranked sample cannot establish complete coverage.

## Evidence
A substantive claim needs exact source text with document ID, fragment ID and inclusive line references.

## Tradeoff
Semantic ranking is useful for discovery but can exclude weakly scored records; exhaustive review therefore reads every frozen source part.

## Final limitation
LIMIT-A05-8: case 05 requires checking source section 8; a first-page or top-ranked sample cannot establish complete coverage.
