"""Thread-safe execution telemetry engine writing structured JSON records."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

TelemetryStatus = Literal["SUCCESS", "DEGRADED", "FAILED"]


class TelemetryEngine:
    """Captures execution latency and status records into a thread-safe JSON log."""

    def __init__(
        self,
        log_path: Path | str = Path("logs/telemetry.json"),
        default_tenant_id: str = "garage-local",
    ) -> None:
        """Initialize the telemetry engine.

        Args:
            log_path: Filesystem path for the JSON array telemetry log.
            default_tenant_id: Fallback tenant identifier when none is explicitly provided.
        """
        self.log_path = Path(log_path)
        self.default_tenant_id = default_tenant_id
        self._lock = threading.Lock()

    def record(
        self,
        agent_name: str,
        latency_seconds: float,
        status: TelemetryStatus,
        tenant_id: str | None = None,
        simulated_token_count: int = 0,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a single telemetry entry to the JSON log array in a thread-safe manner.

        Args:
            agent_name: Logical service or operation name being tracked.
            latency_seconds: Elapsed wall-clock duration in seconds.
            status: Execution outcome ('SUCCESS', 'DEGRADED', or 'FAILED').
            tenant_id: Active session/tenant identifier.
            simulated_token_count: Optional token metric (0 for deterministic local services).
            details: Optional supplemental diagnostic metadata.

        Returns:
            The persisted telemetry entry dictionary.
        """
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "tenant_id": tenant_id or self.default_tenant_id,
            "agent_name": agent_name,
            "latency_seconds": round(max(0.0, latency_seconds), 6),
            "simulated_token_count": max(0, int(simulated_token_count)),
            "status": status,
        }
        if details:
            entry["details"] = details

        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            records = self._read_records_unlocked()
            records.append(entry)
            tmp_path = self.log_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(records, indent=2), encoding="utf-8")
            tmp_path.replace(self.log_path)

        return entry

    def read_all(self) -> list[dict[str, Any]]:
        """Read all recorded telemetry entries safely.

        Returns:
            List of telemetry record dictionaries.
        """
        with self._lock:
            return self._read_records_unlocked()

    def _read_records_unlocked(self) -> list[dict[str, Any]]:
        """Load existing JSON array entries while caller holds the lock."""
        if not self.log_path.exists():
            return []
        raw = self.log_path.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
            logger.warning("Telemetry log %s was not a JSON array; resetting.", self.log_path)
            return []
        except json.JSONDecodeError as exc:
            logger.warning("Corrupt telemetry JSON at %s (%s); resetting.", self.log_path, exc)
            return []

    @contextmanager
    def track(
        self,
        agent_name: str,
        tenant_id: str | None = None,
        simulated_token_count: int = 0,
    ) -> Generator[dict[str, Any], None, None]:
        """Context manager that times an execution block and logs its status.

        Callers can set ``ctx["status"] = "DEGRADED"`` or attach ``ctx["details"]``
        inside the block to record graceful degradation.

        Args:
            agent_name: Logical service or operation name.
            tenant_id: Active session/tenant identifier.
            simulated_token_count: Optional token count metric.

        Yields:
            Mutable context dict where callers may override ``status`` and ``details``.
        """
        ctx: dict[str, Any] = {"status": "SUCCESS", "details": None}
        start = time.perf_counter()
        try:
            yield ctx
        except Exception as exc:
            elapsed = time.perf_counter() - start
            self.record(
                agent_name=agent_name,
                latency_seconds=elapsed,
                status="FAILED",
                tenant_id=tenant_id,
                simulated_token_count=simulated_token_count,
                details={"error": str(exc)},
            )
            raise
        else:
            elapsed = time.perf_counter() - start
            status: TelemetryStatus = ctx.get("status", "SUCCESS")
            self.record(
                agent_name=agent_name,
                latency_seconds=elapsed,
                status=status,
                tenant_id=tenant_id,
                simulated_token_count=simulated_token_count,
                details=ctx.get("details"),
            )
