"""Fault-tolerance utilities: 3-failure circuit breaker, exponential backoff, and fallback cache."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Generic, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

FAILURE_THRESHOLD = 3


class CircuitState(StrEnum):
    """State machine values for the circuit breaker."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class FallbackCache(Generic[T]):
    """Thread-safe in-memory cache supporting graceful degradation."""

    def __init__(self) -> None:
        """Initialize an empty thread-safe fallback cache."""
        self._lock = threading.Lock()
        self._store: dict[str, tuple[T, float]] = {}

    def set(self, key: str, value: T) -> None:
        """Store a cached value with the current monotonic timestamp.

        Args:
            key: Logical cache key.
            value: Value to retain for degraded fallback reads.
        """
        with self._lock:
            self._store[key] = (value, time.monotonic())

    def get(self, key: str, default: T | None = None) -> T | None:
        """Retrieve a cached value or default if absent.

        Args:
            key: Logical cache key.
            default: Value returned when key is missing.

        Returns:
            Cached value if present, otherwise default.
        """
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return default
            return entry[0]

    def clear(self) -> None:
        """Remove all cached entries."""
        with self._lock:
            self._store.clear()


@dataclass(frozen=True)
class ExecutionResult(Generic[T]):
    """Result envelope produced by resilient execution helpers."""

    value: T
    degraded: bool
    circuit_state: CircuitState
    error_message: str | None = None


class CircuitBreaker:
    """Circuit breaker that trips OPEN after exactly 3 consecutive execution failures.

    Supports exponential backoff before probing in HALF_OPEN state and
    graceful failover to a fallback callback or local cache.
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = FAILURE_THRESHOLD,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 30.0,
    ) -> None:
        """Initialize a named circuit breaker.

        Args:
            name: Identifier for logging and diagnostics (e.g., 'ble_heart_rate').
            failure_threshold: Number of consecutive failures before tripping OPEN (default 3).
            base_backoff_seconds: Initial cooldown before allowing a HALF_OPEN probe.
            max_backoff_seconds: Upper bound for exponential backoff cooldown.
        """
        if failure_threshold != FAILURE_THRESHOLD:
            raise ValueError(
                f"Circuit breaker failure_threshold must be {FAILURE_THRESHOLD} per policy."
            )
        self.name = name
        self.failure_threshold = failure_threshold
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self._lock = threading.Lock()
        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures: int = 0
        self._open_count: int = 0
        self._opened_at: float | None = None
        self._last_error: str | None = None

    @property
    def state(self) -> CircuitState:
        """Return the current circuit state, transitioning OPEN -> HALF_OPEN after backoff."""
        with self._lock:
            if self._state == CircuitState.OPEN and self._opened_at is not None:
                if time.monotonic() - self._opened_at >= self._current_backoff_unlocked():
                    self._state = CircuitState.HALF_OPEN
            return self._state

    @property
    def consecutive_failures(self) -> int:
        """Return the current consecutive failure count."""
        with self._lock:
            return self._consecutive_failures

    @property
    def is_open(self) -> bool:
        """Return True when the circuit is currently OPEN (blocking calls)."""
        return self.state == CircuitState.OPEN

    @property
    def last_error(self) -> str | None:
        """Return the most recent error message, if any."""
        with self._lock:
            return self._last_error

    def _current_backoff_unlocked(self) -> float:
        """Compute current exponential backoff duration in seconds."""
        exponent = max(0, self._open_count - 1)
        return min(self.max_backoff_seconds, self.base_backoff_seconds * (2**exponent))

    def next_retry_seconds(self) -> float:
        """Return seconds remaining until the circuit allows a HALF_OPEN retry."""
        with self._lock:
            if self._state != CircuitState.OPEN or self._opened_at is None:
                return 0.0
            elapsed = time.monotonic() - self._opened_at
            return max(0.0, self._current_backoff_unlocked() - elapsed)

    def record_success(self) -> None:
        """Reset failure counters and close the circuit."""
        with self._lock:
            self._consecutive_failures = 0
            self._open_count = 0
            self._opened_at = None
            self._last_error = None
            self._state = CircuitState.CLOSED

    def record_failure(self, error_message: str) -> CircuitState:
        """Record a single failure and trip OPEN at exactly 3 consecutive failures.

        Args:
            error_message: Description of the failure for diagnostics.

        Returns:
            Updated CircuitState after recording the failure.
        """
        with self._lock:
            self._consecutive_failures += 1
            self._last_error = error_message
            if self._consecutive_failures >= self.failure_threshold:
                self._state = CircuitState.OPEN
                self._open_count += 1
                self._opened_at = time.monotonic()
                logger.warning(
                    "Circuit '%s' tripped OPEN after %d consecutive failures (backoff=%.1fs): %s",
                    self.name,
                    self._consecutive_failures,
                    self._current_backoff_unlocked(),
                    error_message,
                )
            return self._state

    def reset(self) -> None:
        """Manually reset the circuit breaker to CLOSED."""
        self.record_success()

    def execute_sync(
        self,
        func: Callable[[], T],
        fallback: Callable[[], T],
    ) -> ExecutionResult[T]:
        """Run a synchronous operation under circuit-breaker protection with fallback.

        Args:
            func: Primary callable to invoke.
            fallback: Graceful degradation callable invoked on failure or OPEN circuit.

        Returns:
            ExecutionResult containing the value and degraded status.
        """
        current_state = self.state
        if current_state == CircuitState.OPEN:
            return ExecutionResult(
                value=fallback(),
                degraded=True,
                circuit_state=CircuitState.OPEN,
                error_message=f"Circuit '{self.name}' is OPEN; serving fallback.",
            )

        try:
            result = func()
            self.record_success()
            return ExecutionResult(
                value=result,
                degraded=False,
                circuit_state=CircuitState.CLOSED,
            )
        except Exception as exc:
            new_state = self.record_failure(str(exc))
            return ExecutionResult(
                value=fallback(),
                degraded=True,
                circuit_state=new_state,
                error_message=str(exc),
            )

    async def execute_async(
        self,
        func: Callable[[], Awaitable[T]],
        fallback: Callable[[], T],
        retries: int = 0,
        retry_base_delay_seconds: float = 0.2,
    ) -> ExecutionResult[T]:
        """Run an async operation with optional exponential backoff retries and fallback.

        Args:
            func: Primary async callable to invoke.
            fallback: Synchronous fallback callable returning a safe degraded value.
            retries: Additional retry attempts on transient errors before returning fallback.
            retry_base_delay_seconds: Base delay between inline retries.

        Returns:
            ExecutionResult containing the value and degraded status.
        """
        current_state = self.state
        if current_state == CircuitState.OPEN:
            return ExecutionResult(
                value=fallback(),
                degraded=True,
                circuit_state=CircuitState.OPEN,
                error_message=f"Circuit '{self.name}' is OPEN; serving fallback.",
            )

        last_exc: Exception | None = None
        attempts = 1 + max(0, retries)
        for attempt in range(attempts):
            try:
                result = await func()
                self.record_success()
                return ExecutionResult(
                    value=result,
                    degraded=False,
                    circuit_state=CircuitState.CLOSED,
                )
            except Exception as exc:
                last_exc = exc
                new_state = self.record_failure(str(exc))
                if new_state == CircuitState.OPEN or attempt == attempts - 1:
                    return ExecutionResult(
                        value=fallback(),
                        degraded=True,
                        circuit_state=new_state,
                        error_message=str(exc),
                    )
                await asyncio.sleep(retry_base_delay_seconds * (2**attempt))

        return ExecutionResult(
            value=fallback(),
            degraded=True,
            circuit_state=self.state,
            error_message=str(last_exc) if last_exc is not None else "Unknown error",
        )


def build_degraded_context_warning(service_name: str, reason: str) -> dict[str, Any]:
    """Construct a structured degraded-state warning payload for observability and UI banners.

    Args:
        service_name: Name of the degraded component or BLE sensor.
        reason: Human-readable root cause.

    Returns:
        Structured dictionary describing the degraded condition.
    """
    return {
        "service": service_name,
        "status": "DEGRADED",
        "warning": f"{service_name} is operating in degraded mode: {reason}",
    }
