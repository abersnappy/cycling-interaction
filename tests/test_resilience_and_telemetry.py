"""Unit tests for the 3-failure circuit breaker, fallback cache, and telemetry engine."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.resilience_handler import (
    CircuitBreaker,
    CircuitState,
    FallbackCache,
    build_degraded_context_warning,
)
from app.services.telemetry_engine import TelemetryEngine


def test_circuit_breaker_trips_at_exactly_three_failures() -> None:
    """Circuit must stay CLOSED for 1-2 failures and trip OPEN on the 3rd failure."""
    cb = CircuitBreaker(name="ble_trainer", base_backoff_seconds=10.0)

    def _boom() -> str:
        raise RuntimeError("GATT write timeout")

    r1 = cb.execute_sync(_boom, fallback=lambda: "cached")
    assert r1.degraded is True
    assert r1.circuit_state == CircuitState.CLOSED
    assert cb.consecutive_failures == 1

    r2 = cb.execute_sync(_boom, fallback=lambda: "cached")
    assert r2.circuit_state == CircuitState.CLOSED
    assert cb.consecutive_failures == 2

    r3 = cb.execute_sync(_boom, fallback=lambda: "cached")
    assert r3.circuit_state == CircuitState.OPEN
    assert cb.is_open is True
    assert cb.consecutive_failures == 3

    # Subsequent call short-circuits directly to fallback without invoking primary
    called = False

    def _should_not_run() -> str:
        nonlocal called
        called = True
        return "live"

    r4 = cb.execute_sync(_should_not_run, fallback=lambda: "cached-open")
    assert called is False
    assert r4.value == "cached-open"
    assert r4.degraded is True
    assert r4.circuit_state == CircuitState.OPEN

    cb.reset()
    assert cb.state == CircuitState.CLOSED
    assert cb.consecutive_failures == 0


def test_circuit_breaker_rejects_non_policy_threshold() -> None:
    """Enforce mandatory 3-failure threshold policy."""
    with pytest.raises(ValueError):
        CircuitBreaker(name="invalid", failure_threshold=5)


def test_fallback_cache_and_warning_helper() -> None:
    """Verify thread-safe cache operations and degraded warning structure."""
    cache: FallbackCache[int] = FallbackCache()
    assert cache.get("hr", default=-1) == -1
    cache.set("hr", 142)
    assert cache.get("hr") == 142
    cache.clear()
    assert cache.get("hr") is None

    warning = build_degraded_context_warning("ble_hr", "Fenix 6 Pro out of range")
    assert warning["status"] == "DEGRADED"
    assert "ble_hr" in warning["warning"]


def test_telemetry_engine_records_valid_json_array(tmp_path: Path) -> None:
    """Verify sequential append preserves a valid JSON array with SUCCESS/DEGRADED/FAILED."""
    log_file = tmp_path / "telemetry.json"
    engine = TelemetryEngine(log_path=log_file, default_tenant_id="test-garage")

    with engine.track("ble_scan"):
        _ = 1 + 1

    with engine.track("ble_connect_heart_rate") as ctx:
        ctx["status"] = "DEGRADED"
        ctx["details"] = {"reason": "timeout"}

    with pytest.raises(RuntimeError):
        with engine.track("bad_op"):
            raise RuntimeError("boom")

    records = json.loads(log_file.read_text(encoding="utf-8"))
    assert isinstance(records, list)
    assert len(records) == 3
    assert [r["status"] for r in records] == ["SUCCESS", "DEGRADED", "FAILED"]
    assert all(r["tenant_id"] == "test-garage" for r in records)
    assert all(r["latency_seconds"] >= 0.0 for r in records)
