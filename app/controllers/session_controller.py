"""REST session lifecycle controller and 1 Hz Server-Sent Events (SSE) telemetry stream."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.models.ride import (
    ErgTargetRequest,
    SessionActionResponse,
    SessionBiasRequest,
    SessionSnapshot,
    SessionStartRequest,
)
from app.services.session_coordinator import SessionCoordinator

router = APIRouter(tags=["session"])


def _coordinator(request: Request) -> SessionCoordinator:
    """Resolve SessionCoordinator from FastAPI application state."""
    return request.app.state.coordinator


@router.get("/api/session/snapshot", response_model=SessionSnapshot)
async def get_session_snapshot(request: Request) -> SessionSnapshot:
    """Return the latest live ride snapshot (stateless read)."""
    return _coordinator(request).get_snapshot()


@router.post("/api/session/start", response_model=SessionActionResponse)
async def start_session(
    request: Request,
    payload: SessionStartRequest,
) -> SessionActionResponse:
    """Start a new structured workout or Free Ride session with optional virtual partner."""
    try:
        return await _coordinator(request).start_session(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/session/pause", response_model=SessionActionResponse)
async def pause_session(request: Request) -> SessionActionResponse:
    """Pause the active ride session."""
    return await _coordinator(request).pause_session()


@router.post("/api/session/resume", response_model=SessionActionResponse)
async def resume_session(request: Request) -> SessionActionResponse:
    """Resume a paused ride session."""
    return await _coordinator(request).resume_session()


@router.post("/api/session/bias", response_model=SessionActionResponse)
async def adjust_workout_bias(
    request: Request,
    payload: SessionBiasRequest,
) -> SessionActionResponse:
    """Adjust structured workout intensity bias (+/-%) mid-ride."""
    return await _coordinator(request).adjust_bias(
        delta_pct=payload.delta_pct,
        bias_pct=payload.bias_pct,
    )


@router.post("/api/session/erg", response_model=SessionActionResponse)
async def set_manual_erg(
    request: Request,
    payload: ErgTargetRequest,
) -> SessionActionResponse:
    """Set Free Ride ERG target wattage directly on the Kurt Kinetic Smart Control."""
    return await _coordinator(request).set_manual_erg_watts(payload.target_watts)


@router.post("/api/session/finish", response_model=SessionActionResponse)
async def finish_session(request: Request) -> SessionActionResponse:
    """Stop the ride, persist all samples to SQLite, and return the summary."""
    return await _coordinator(request).finish_session()


@router.get("/api/telemetry/stream")
async def stream_telemetry(
    request: Request,
    max_events: int | None = Query(default=None, ge=1, le=1000),
) -> StreamingResponse:
    """Stream 1 Hz live SessionSnapshot updates over Server-Sent Events (SSE).

    Read-only unidirectional stream paired with stateless REST control endpoints.
    """
    coordinator = _coordinator(request)
    queue = coordinator.subscribe()

    async def event_generator() -> AsyncGenerator[str, None]:
        sent = 0
        try:
            # Emit immediate snapshot so the garage HUD renders without waiting 1s
            initial = coordinator.get_snapshot()
            yield f"data: {initial.model_dump_json()}\n\n"
            sent += 1
            if max_events is not None and sent >= max_events:
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    snapshot = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {snapshot.model_dump_json()}\n\n"
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        break
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            coordinator.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
