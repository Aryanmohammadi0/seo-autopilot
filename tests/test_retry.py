from __future__ import annotations

from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
import pytest

from seo_autopilot.adapters._retry import (
    RetryPolicy,
    compute_delay,
    execute_with_retry,
    extract_httpx_retry_after,
    is_retryable_httpx_error,
    parse_retry_after,
)


def _http_status_error(
    status_code: int,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.com/api")
    response = httpx.Response(status_code, headers=headers, request=request)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=request, response=response)


class TestRetryPolicyAndBackoff:
    def test_policy_rejects_invalid_bounds(self) -> None:
        with pytest.raises(ValueError, match="max_retries"):
            RetryPolicy(max_retries=-1)
        with pytest.raises(ValueError, match="base_delay"):
            RetryPolicy(base_delay=-0.1)
        with pytest.raises(ValueError, match="max_delay"):
            RetryPolicy(max_delay=-1.0)
        with pytest.raises(ValueError, match="jitter_ratio"):
            RetryPolicy(jitter_ratio=1.5)

    def test_exponential_backoff_with_deterministic_jitter_and_cap(self) -> None:
        policy = RetryPolicy(base_delay=1.0, max_delay=5.0, jitter_ratio=0.2)

        # rng() == 0.5 -> zero offset (exact exponential progression, capped at 5.0)
        assert compute_delay(0, policy, rng=lambda: 0.5) == pytest.approx(1.0)
        assert compute_delay(1, policy, rng=lambda: 0.5) == pytest.approx(2.0)
        assert compute_delay(2, policy, rng=lambda: 0.5) == pytest.approx(4.0)
        assert compute_delay(3, policy, rng=lambda: 0.5) == pytest.approx(5.0)

        # rng() == 0.0 -> -20% jitter; rng() == 1.0 -> +20% jitter (capped at max_delay)
        assert compute_delay(0, policy, rng=lambda: 0.0) == pytest.approx(0.8)
        assert compute_delay(0, policy, rng=lambda: 1.0) == pytest.approx(1.2)
        assert compute_delay(3, policy, rng=lambda: 1.0) == pytest.approx(5.0)

    def test_parse_retry_after_seconds_http_date_and_clamping(self) -> None:
        now = datetime(2026, 12, 30, 21, 0, 0, tzinfo=UTC)
        future_date = format_datetime(datetime(2026, 12, 30, 21, 0, 7, tzinfo=UTC), usegmt=True)
        past_date = format_datetime(datetime(2026, 12, 30, 20, 59, 0, tzinfo=UTC), usegmt=True)

        assert parse_retry_after("3") == pytest.approx(3.0)
        assert parse_retry_after("1.5") == pytest.approx(1.5)
        assert parse_retry_after("-10") == pytest.approx(0.0)
        assert parse_retry_after(future_date, now=now) == pytest.approx(7.0)
        assert parse_retry_after(past_date, now=now) == pytest.approx(0.0)
        assert parse_retry_after("not-a-date", now=now) is None
        assert parse_retry_after("   ") is None
        assert parse_retry_after(None) is None

        # compute_delay clamps Retry-After into [0.0, max_delay]
        policy = RetryPolicy(max_delay=10.0)
        assert compute_delay(0, policy, retry_after=999.0) == pytest.approx(10.0)
        assert compute_delay(0, policy, retry_after=-5.0) == pytest.approx(0.0)
        assert compute_delay(0, policy, retry_after=4.5) == pytest.approx(4.5)


class TestExecuteWithRetry:
    @pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
    def test_non_transient_4xx_fails_immediately_with_zero_retries(self, status_code: int) -> None:
        policy = RetryPolicy(max_retries=3, base_delay=0.5)
        attempts = 0
        sleeps: list[float] = []

        def operation() -> str:
            nonlocal attempts
            attempts += 1
            raise _http_status_error(status_code)

        with pytest.raises(httpx.HTTPStatusError):
            execute_with_retry(
                operation,
                policy=policy,
                is_retryable=lambda exc: is_retryable_httpx_error(exc, policy),
                extract_retry_after=extract_httpx_retry_after,
                sleep=sleeps.append,
                rng=lambda: 0.5,
            )

        assert attempts == 1
        assert sleeps == []

    def test_retries_transient_429_5xx_and_timeout_then_succeeds(self) -> None:
        policy = RetryPolicy(max_retries=3, base_delay=1.0, max_delay=10.0, jitter_ratio=0.0)
        outcomes: list[Exception | str] = [
            _http_status_error(429, headers={"Retry-After": "2"}),
            _http_status_error(503),
            httpx.ReadTimeout("timed out"),
            "ok",
        ]
        sleeps: list[float] = []

        def operation() -> str:
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        result = execute_with_retry(
            operation,
            policy=policy,
            is_retryable=lambda exc: is_retryable_httpx_error(exc, policy),
            extract_retry_after=extract_httpx_retry_after,
            sleep=sleeps.append,
            rng=lambda: 0.5,
        )

        assert result == "ok"
        assert sleeps == [2.0, 2.0, 4.0]

    def test_exhausted_retries_raises_last_exception(self) -> None:
        policy = RetryPolicy(max_retries=2, base_delay=0.5, jitter_ratio=0.0)
        attempts = 0
        sleeps: list[float] = []

        def operation() -> str:
            nonlocal attempts
            attempts += 1
            raise _http_status_error(502)

        with pytest.raises(httpx.HTTPStatusError):
            execute_with_retry(
                operation,
                policy=policy,
                is_retryable=lambda exc: is_retryable_httpx_error(exc, policy),
                sleep=sleeps.append,
                rng=lambda: 0.5,
            )

        assert attempts == 3
        assert sleeps == [0.5, 1.0]
