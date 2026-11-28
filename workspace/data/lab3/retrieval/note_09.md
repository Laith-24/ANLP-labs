# Retrieval engineering case 09
Inverted indexes locate exact terms; semantic vectors retrieve paraphrases rather than guarantee enumeration.
This is an original synthetic technical case, not a measured production benchmark. Case reference CASE-009.

## Purpose
Inverted indexes locate exact terms; semantic vectors retrieve paraphrases rather than guarantee enumeration.

## Failure boundary
A crash after operation 11 can leave the file move committed while the remote index update remains uncertain.

## Stable identity
Document identity is a persisted UUID; moving the path must preserve that identity and the source byte hash.

## Recovery
Resume from durable checkpoints and reconcile operation keys before retrying an uncertain external write.

## Resource policy
Reserve input and output tokens before each model call; a restart retains cumulative spending.

## Evidence
A substantive claim needs exact source text with document ID, fragment ID and inclusive line references.

## Tradeoff
Semantic ranking is useful for discovery but can exclude weakly scored records; exhaustive review therefore reads every frozen source part.

## Final limitation
Limitation: this case assumes immutable source versions and a finite corpus; replacement and deletion require a separate version policy (retrieval).
