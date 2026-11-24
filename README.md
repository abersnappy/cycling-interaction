# Garage Cycling Training Partner

A local, offline-ready indoor cycling companion for macOS built for:

- **Kurt Kinetic Smart Control** wheel-on trainer (FTMS `0x1826` + Kinetic Smart Control fallback for automatic ERG resistance control)
- **Garmin Fenix 6 Pro** (live BLE Heart Rate via *Broadcast Heart Rate* mode, `0x180D`)
- **Bluetooth Cadence Sensor** (standard BLE Cycling Speed & Cadence `0x1816`)

## Key Features (v1)

- **Structured Workouts with Auto-ERG**: Built-in starter workouts (*Warmup*, *Sweet Spot 2x10*, *VO2max 30/30s*, *Quick 3-Min Demo*) plus custom interval builder and live `+/-5%` intensity bias.
- **Virtual Training Partner**: Race against a configurable wattage **Pacer Bot** or any of your saved rides as a **Past-Ride Ghost** on a live distance/time gap track.
- **Built-in Simulator Mode**: Test workouts, ERG transitions, pacer gaps, sensor dropouts, and `.FIT` export away from the bike.
- **Fault-Tolerant BLE Handling**: Per-sensor 3-failure circuit breaker with graceful degradation — if your watch HR or cadence drops mid-ride, recording continues safely with self-healing guidance.
- **Local SQLite History & Garmin `.FIT` Export**: One-click standard `.fit` download ready to upload to **Garmin Connect** or **Strava**.

## Quick Start (macOS)

```bash
# 1. Activate the virtual environment
source .venv/bin/activate

# 2. Start the local server
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in Safari, Chrome, or Arc (and mirror to your garage TV if desired).

## Pairing Your Garage Hardware

1. Open the **Sensors & Profile** tab and toggle **Simulator Mode** **OFF**.
2. **Kurt Kinetic Smart Control**: Ensure wall power is plugged in, spin the rear wheel briefly to wake BLE, and close Zwift/Kinetic Fit if open on another device.
3. **Garmin Fenix 6 Pro**: On the watch, open **Settings > Sensors & Accessories > Wrist Heart Rate > Broadcast Heart Rate** (or *Broadcast During Activity*).
4. **BLE Cadence Sensor**: Spin the cranks 2–3 times to wake the sensor.
5. Click **Scan BLE Devices** and assign each discovered device to **Trainer**, **HR**, and **Cadence**.

> **macOS Bluetooth Permission Note:** On first BLE scan, macOS may prompt you to allow Bluetooth access for Terminal/Python under **System Settings > Privacy & Security > Bluetooth**.

## Running Tests & Linting

```bash
.venv/bin/pytest -v
.venv/bin/ruff check app tests
```
