# Checkpoint resource accounting
Original synthetic teaching note; not a measured production result.

## Purpose
Restarting a checkpointed task retains its cumulative model and tool spending.

## Method
Reserve input and output tokens before each model request, including compaction.

## Limitation
This example assumes a finite immutable source set; version replacement needs a separate policy.
