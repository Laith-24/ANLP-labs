# Durable checkpoint recovery
Original synthetic teaching note; not a measured production result.

## Purpose
A persisted thread recovers conversation progress after a worker process exits.

## Method
Persist checkpoints before acknowledging a completed processing step.

## Limitation
This example assumes a finite immutable source set; version replacement needs a separate policy.
