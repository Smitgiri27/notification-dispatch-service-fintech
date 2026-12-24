"""Exponential backoff calculation for background job retries."""

from __future__ import annotations


def calculate_backoff_delay(
    retry_count: int,
    *,
    base_delay: float = 2.0,
    maximum_delay: float = 60.0,
) -> float:
    """Compute retry delay using ``min(base_delay * (2 ** retry_count), maximum_delay)``.

    Schedule with default ``base_delay=2.0`` and ``maximum_delay=60.0``:
      - retry_count=0 (first retry)  -> 2.0 seconds
      - retry_count=1 (second retry) -> 4.0 seconds
      - retry_count=2 (third retry)  -> 8.0 seconds
      - retry_count=3 (fourth retry) -> 16.0 seconds
    """
    if retry_count < 0:
        raise ValueError("retry_count must be >= 0")
    if base_delay <= 0:
        raise ValueError("base_delay must be > 0")
    if maximum_delay < base_delay:
        raise ValueError("maximum_delay must be >= base_delay")
    return min(base_delay * (2 ** retry_count), maximum_delay)
