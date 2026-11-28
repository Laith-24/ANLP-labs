# Durable checkpoint storage case 17
A persisted thread can recover conversation progress after a worker process exits.
This is an original synthetic technical case, not a measured production benchmark. Case reference CASE-017.

## Purpose
A persisted thread can recover conversation progress after a worker process exits.

## Failure boundary
A crash after operation 19 can leave the file move committed while the remote index update remains uncertain.

## Recovery contract TXN-042
TXN-042: reserve the document UUID before publishing excerpt records.

## Recovery
Resume from durable checkpoints and reconcile operation keys before retrying an uncertain external write.

## Resource policy
Reserve input and output tokens before each model call; a restart retains cumulative spending.

## Evidence
A substantive claim needs exact source text with document ID, fragment ID and inclusive line references.

## Tradeoff
Semantic ranking is useful for discovery but can exclude weakly scored records; exhaustive review therefore reads every frozen source part.

## Final limitation
Limitation: this case assumes immutable source versions and a finite corpus; replacement and deletion require a separate version policy (storage).
