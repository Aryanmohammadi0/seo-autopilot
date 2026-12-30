from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
import openai

_DEFAULT_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, *range(500, 600)})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded exponential backoff retry configuration for adapter HTTP/API calls."""

    max_retries: int = 3
    base_delay: float = 0.5
    max_delay: float = 30.0
    jitter_ratio: float = 0.2
    retryable_status_codes: frozenset[int] = _DEFAULT_RETRYABLE_STATUS_CODES

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        if self.base_delay < 0:
            raise ValueError("base_delay must be >= 0.")
        if self.max_delay < 0:
            raise ValueError("max_delay must be >= 0.")
        if not 0.0 <= self.jitter_ratio <= 1.0:
            raise ValueError("jitter_ratio must be between 0.0 and 1.0.")


def parse_retry_after(
    header_value: str | None,
    *,
    now: datetime | None = None,
) -> float | None:
    """Parse an HTTP Retry-After header (delta-seconds or RFC 9110 HTTP-date)."""
    if header_value is None:
        return None
    cleaned = header_value.strip()
    if not cleaned:
        return None

    try:
        seconds = float(cleaned)
    except ValueError:
        seconds = None

    if seconds is not None:
        return max(0.0, seconds)

    try:
        target = parsedate_to_datetime(cleaned)
    except (TypeError, ValueError, IndexError):
        return None

    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    current = now if now is not None else datetime.now(UTC)
    return max(0.0, (target.astimezone(UTC) - current.astimezone(UTC)).total_seconds())


def compute_delay(
    attempt: int,
    policy: RetryPolicy,
    *,
    retry_after: float | None = None,
    rng: Callable[[], float] = random.random,
) -> float:
    """Compute bounded backoff delay in seconds, honoring Retry-After when present."""
    if retry_after is not None:
        return max(0.0, min(retry_after, policy.max_delay))

    raw_delay = min(policy.max_delay, policy.base_delay * (2**attempt))
    if policy.jitter_ratio == 0.0 or raw_delay == 0.0:
        return max(0.0, raw_delay)

    jitter_span = raw_delay * policy.jitter_ratio
    offset = (rng() * 2.0 - 1.0) * jitter_span
    return max(0.0, min(policy.max_delay, raw_delay + offset))


def execute_with_retry[T](
    operation: Callable[[], T],
    *,
    policy: RetryPolicy,
    is_retryable: Callable[[Exception], bool],
    extract_retry_after: Callable[[Exception], float | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
) -> T:
    """Execute `operation` with bounded retries on transient failures."""
    attempt = 0
    while True:
        try:
            return operation()
        except Exception as exc:
            if attempt >= policy.max_retries or not is_retryable(exc):
                raise
            retry_after = extract_retry_after(exc) if extract_retry_after is not None else None
            delay = compute_delay(attempt, policy, retry_after=retry_after, rng=rng)
            sleep(delay)
            attempt += 1


def is_retryable_httpx_error(exc: Exception, policy: RetryPolicy) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in policy.retryable_status_codes
    return False


def extract_httpx_retry_after(
    exc: Exception,
    *,
    now: datetime | None = None,
) -> float | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return parse_retry_after(exc.response.headers.get("Retry-After"), now=now)
    return None


def is_retryable_openai_error(exc: Exception, policy: RetryPolicy) -> bool:
    if isinstance(
        exc,
        (
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.RateLimitError,
            openai.InternalServerError,
        ),
    ):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code in policy.retryable_status_codes
    return False


def extract_openai_retry_after(
    exc: Exception,
    *,
    now: datetime | None = None,
) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    header_value = headers.get("Retry-After") or headers.get("retry-after")
    return parse_retry_after(header_value, now=now)
