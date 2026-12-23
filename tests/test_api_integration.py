"""End-to-end FastAPI integration tests for sensors, workouts, Ghost racing, and .FIT export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.services.fit_exporter import validate_fit_bytes


@pytest.mark.asyncio
async def test_full_garage_ride_lifecycle_and_fit_download(tmp_path: Path) -> None:
    """Verify profile, scan, dropout, workout ride, save, .FIT download, and Ghost racing."""
    app = create_app(
        db_path=tmp_path / "integration.db",
        telemetry_path=tmp_path / "telemetry.json",
        start_background_loop=False,
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Health & default profile
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["simulator_mode"] is True

        prof = await client.put("/api/profile", json={"ftp_watts": 220, "weight_kg": 76.0})
        assert prof.status_code == 200
        assert prof.json()["ftp_watts"] == 220

        # 2. Sensor scan (BLE + ANT+) & pairing mixed BLE trainer + ANT+ cadence sensor
        scan = await client.post("/api/sensors/scan")
        assert scan.status_code == 200
        scan_body = scan.json()
        assert scan_body["ant_dongle_detected"] is True
        transports = {d["transport"] for d in scan_body["devices"]}
        assert transports == {"ble", "ant_plus"}

        ant_cadence = next(
            d
            for d in scan_body["devices"]
            if d["transport"] == "ant_plus" and "cadence" in d["detected_roles"]
        )
        pair_ant = await client.post(
            "/api/sensors/connect",
            json={
                "role": "cadence",
                "address": ant_cadence["address"],
                "name": ant_cadence["name"],
                "transport": "ant_plus",
                "ant_device_type": ant_cadence["ant_device_type"],
                "ant_device_number": ant_cadence["ant_device_number"],
            },
        )
        assert pair_ant.status_code == 200
        assert pair_ant.json()["transport"] == "ant_plus"

        drop = await client.post(
            "/api/sensors/simulator/dropout",
            json={"role": "heart_rate", "dropped": True},
        )
        assert drop.status_code == 200
        assert drop.json()["degraded"] is True
        assert drop.json()["sensors"]["heart_rate"]["circuit_open"] is True

        # 3. Pick a starter workout and start session with Pacer Bot
        workouts = (await client.get("/api/workouts")).json()["workouts"]
        wo_id = workouts[0]["id"]

        start_res = await client.post(
            "/api/session/start",
            json={
                "title": "Garage Integration Ride",
                "workout_id": wo_id,
                "pacer": {"mode": "bot", "label": "Pacer 180W", "target_watts": 180},
            },
        )
        assert start_res.status_code == 200
        assert start_res.json()["status"] == "active"

        # 4. Drive deterministic 1 Hz ticks (while HR is degraded, ride still records!)
        coordinator = app.state.coordinator
        for _ in range(3):
            snap = await coordinator.step_once()
            assert snap.telemetry.heart_rate_bpm is None
            assert snap.sensors.degraded is True

        # Restore Fenix 6 Pro HR mid-ride
        restore = await client.post(
            "/api/sensors/simulator/dropout",
            json={"role": "heart_rate", "dropped": False},
        )
        assert restore.json()["degraded"] is False

        for _ in range(3):
            snap = await coordinator.step_once()
            assert snap.telemetry.heart_rate_bpm is not None

        # 5. Pause (idempotent), adjust intensity bias, resume
        p1 = await client.post("/api/session/pause")
        p2 = await client.post("/api/session/pause")
        assert p1.json()["status"] == "paused"
        assert p2.json()["status"] == "paused"

        bias = await client.post("/api/session/bias", json={"delta_pct": 5})
        assert bias.status_code == 200
        assert bias.json()["snapshot"]["workout"]["intensity_bias_pct"] == 105

        resumed = await client.post("/api/session/resume")
        assert resumed.json()["status"] == "active"
        await coordinator.step_once()

        # 6. Finish & save ride
        finished = await client.post("/api/session/finish")
        assert finished.status_code == 200
        summary = finished.json()["ride_summary"]
        assert summary["duration_seconds"] == 7
        assert summary["degraded_events"] == 1
        ride_id = summary["id"]

        # 7. Download .FIT file and verify binary CRC-16 integrity
        fit_resp = await client.get(f"/api/rides/{ride_id}/fit")
        assert fit_resp.status_code == 200
        assert fit_resp.headers["content-type"] == "application/octet-stream"
        assert validate_fit_bytes(fit_resp.content)["valid"] is True

        # 8. Start a second ride racing Ride #1 as a Past-Ride Ghost!
        ghost_start = await client.post(
            "/api/session/start",
            json={
                "workout_id": None,
                "free_ride_target_watts": 210,
                "pacer": {"mode": "ghost", "label": "My Ghost", "ghost_ride_id": ride_id},
            },
        )
        assert ghost_start.status_code == 200
        g_snap = await coordinator.step_once()
        assert g_snap.pacer.mode == "ghost"
        assert g_snap.pacer.partner_power_watts > 0

        # Manual ERG adjustment in Free Ride mode
        erg = await client.post("/api/session/erg", json={"target_watts": 240})
        assert erg.status_code == 200
        assert erg.json()["snapshot"]["workout"]["target_watts"] == 240

        # Verify standalone iPhone/iPad mobile app is served cleanly at /mobile/
        mob_redirect = await client.get("/mobile", follow_redirects=False)
        assert mob_redirect.status_code in (302, 307)
        mob_html = await client.get("/mobile/")
        assert mob_html.status_code == 200
        assert "Garage Partner" in mob_html.text
        mob_js = await client.get("/mobile/js/ble_protocols.js")
        assert mob_js.status_code == 200

        # Verify SSE endpoint emits immediate valid JSON event
        stream_resp = await client.get("/api/telemetry/stream?max_events=1")
        assert stream_resp.status_code == 200
        assert "text/event-stream" in stream_resp.headers["content-type"]
        data_lines = [ln for ln in stream_resp.text.splitlines() if ln.startswith("data: ")]
        assert len(data_lines) == 1
        payload = json.loads(data_lines[0].removeprefix("data: "))
        assert "telemetry" in payload
        assert "pacer" in payload
