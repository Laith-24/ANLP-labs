# Retention audit case 03
A frozen retention review must inspect every source part before claiming full coverage.
This is an original synthetic technical case, not a measured production benchmark. Case reference CASE-003.

## Purpose
A frozen retention review must inspect every source part before claiming full coverage.

## Failure boundary
LIMIT-A03-2: case 03 requires checking source section 2; a first-page or top-ranked sample cannot establish complete coverage.

## Stable identity
Document identity is a persisted UUID; moving the path must preserve that identity and the source byte hash.

## Recovery
Resume from durable checkpoints and reconcile operation keys before retrying an uncertain external write.

## Resource policy
LIMIT-A03-5: case 03 requires checking source section 5; a first-page or top-ranked sample cannot establish complete coverage.

## Evidence
A substantive claim needs exact source text with document ID, fragment ID and inclusive line references.

## Tradeoff
Semantic ranking is useful for discovery but can exclude weakly scored records; exhaustive review therefore reads every frozen source part.

## Final limitation
LIMIT-A03-8: case 03 requires checking source section 8; a first-page or top-ranked sample cannot establish complete coverage.
