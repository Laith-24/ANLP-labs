# Service recovery after a timeout
Original synthetic teaching note; not a measured production result.

## Purpose
A timed-out publication can have committed remotely even when the client saw no response.

## Method
A retry must reuse the operation identity and inspect the destination state.

## Limitation
This example assumes a finite immutable source set; version replacement needs a separate policy.
