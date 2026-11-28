# Idempotent external publication
Original synthetic teaching note; not a measured production result.

## Purpose
A graph checkpoint does not make a separately published external side effect exactly once.

## Method
Reserve a stable operation key and reconcile uncertain index writes before retry.

## Limitation
This example assumes a finite immutable source set; version replacement needs a separate policy.
