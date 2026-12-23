"""FastAPI application bootstrap for the Garage Cycling Training Partner."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.controllers import (
    rides_controller,
    sensors_controller,
    session_controller,
    workouts_controller,
)
from app.services.ble_manager import BleSensorManager
from app.services.database import DatabaseService
from app.services.session_coordinator import SessionCoordinator
from app.services.telemetry_engine import TelemetryEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_DIR = Path(__file__).parent / "static"
MOBILE_DIR = Path(__file__).resolve().parent.parent / "mobile"


class HealthResponse(BaseModel):
    """Health check response model."""

    status: str
    app: str
    simulator_mode: bool


def create_app(
    db_path: Path | str = Path("data/cycling_partner.db"),
    telemetry_path: Path | str = Path("logs/telemetry.json"),
    start_background_loop: bool = True,
    tick_interval_seconds: float = 1.0,
) -> FastAPI:
    """Construct and wire the modular FastAPI application.

    Args:
        db_path: Path to SQLite database file.
        telemetry_path: Path to structured telemetry JSON log.
        start_background_loop: Whether to launch the 1 Hz background loop on startup.
        tick_interval_seconds: Tick interval for the 1 Hz loop.

    Returns:
        Configured FastAPI instance.
    """
    db = DatabaseService(db_path=db_path)
    telemetry = TelemetryEngine(log_path=telemetry_path)
    ble_manager = BleSensorManager(telemetry=telemetry)
    coordinator = SessionCoordinator(
        db=db,
        ble_manager=ble_manager,
        telemetry=telemetry,
        tick_interval_seconds=tick_interval_seconds,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        if start_background_loop:
            await coordinator.start_background_loop()
        try:
            yield
        finally:
            await coordinator.stop_background_loop()

    app = FastAPI(
        title="Garage Cycling Training Partner",
        version="0.1.0",
        description=(
            "Local indoor cycling companion for Kurt Kinetic Smart Control, "
            "Garmin Fenix 6 Pro (BLE HR), and Bluetooth cadence sensors."
        ),
        lifespan=lifespan,
    )

    app.state.db = db
    app.state.telemetry = telemetry
    app.state.ble_manager = ble_manager
    app.state.coordinator = coordinator

    app.include_router(sensors_controller.router)
    app.include_router(workouts_controller.router)
    app.include_router(session_controller.router)
    app.include_router(rides_controller.router)

    @app.get("/api/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        """Return local service health and active sensor mode."""
        return HealthResponse(
            status="ok",
            app="Garage Cycling Training Partner",
            simulator_mode=ble_manager.simulator_mode,
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    if MOBILE_DIR.exists():

        @app.get("/mobile", include_in_schema=False)
        async def mobile_redirect() -> RedirectResponse:
            """Redirect /mobile to /mobile/ so relative paths resolve cleanly."""
            return RedirectResponse(url="/mobile/")

        @app.get("/mobile/", include_in_schema=False)
        async def mobile_index() -> FileResponse:
            """Serve single-request standalone HTML so iOS Bluefy loads with zero subfetches."""
            standalone = MOBILE_DIR / "standalone.html"
            target = standalone if standalone.exists() else MOBILE_DIR / "index.html"
            return FileResponse(target, headers={"Cache-Control": "no-store"})

        app.mount(
            "/mobile",
            StaticFiles(directory=MOBILE_DIR, html=True),
            name="mobile",
        )

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        """Serve the Garage Cycling Training Partner single-page browser UI."""
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
