# Garage Cycling Training Partner

A local, offline-ready indoor cycling companion for macOS with **dual Bluetooth (BLE) + ANT+ support**, built for:

- **Kurt Kinetic Smart Control** wheel-on trainer (BLE FTMS `0x1826`, Kinetic Smart Control fallback, or ANT+ FE-C `DeviceType=17` for automatic ERG resistance control)
- **Garmin Fenix 6 Pro** (live Heart Rate via *Broadcast Heart Rate* over BLE `0x180D` or ANT+ `DeviceType=120`)
- **ANT+ or Bluetooth Cadence Sensor** (ANT+ Dedicated Cadence `DeviceType=122`, ANT+ Speed & Cadence `DeviceType=121`, or BLE CSC `0x1816`)

## Key Features (v1)

- **Dual BLE + ANT+ Sensor Hub**: Mix and match BLE and ANT+ sensors in the same ride (e.g., Kurt Kinetic over BLE, Fenix 6 Pro over BLE or ANT+, and an ANT+ cadence sensor via USB dongle).
- **Structured Workouts with Auto-ERG**: Built-in starter workouts (*Warmup*, *Sweet Spot 2x10*, *VO2max 30/30s*, *Quick 3-Min Demo*) plus custom interval builder and live `+/-5%` intensity bias.
- **Virtual Training Partner**: Race against a configurable wattage **Pacer Bot** or any of your saved rides as a **Past-Ride Ghost** on a live distance/time gap track.
- **Built-in Simulator Mode**: Test mixed BLE + ANT+ pairing, workouts, ERG transitions, pacer gaps, sensor dropouts, and `.FIT` export away from the bike.
- **Fault-Tolerant Sensor Handling**: Per-sensor 3-failure circuit breaker with graceful degradation — if your watch HR, cadence, or ANT+ stick drops mid-ride, recording continues safely with self-healing guidance.
- **Local SQLite History & Garmin `.FIT` Export**: One-click standard `.fit` download ready to upload to **Garmin Connect** or **Strava**.

## Running on iPhone 17 or iPad in the Garage (No Laptop Needed!)

The `mobile/` folder is a **100% standalone Web Bluetooth web app** designed for **iPhone 17** (portrait) and **iPad** (landscape) — all Bluetooth sensor connections, ERG resistance control, workouts, virtual pacer, ride storage, and `.FIT` export run directly on your iPhone/iPad.

> **Important Apple iOS Note:** Safari does not support Web Bluetooth. Install the free **Bluefy – Web BLE Browser** from the iOS App Store on your iPhone 17 or iPad to connect directly to your Kurt Kinetic Smart Control and Garmin Fenix 6 Pro.

### Option A — Open Over Home Wi-Fi (Mac Stays Inside the House)

1. On your Mac (anywhere on the same Wi-Fi), start the server bound to LAN (`0.0.0.0`):
   ```bash
   .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8088
   ```
2. In **Bluefy** on your iPhone 17 or iPad in the garage, open:
   ```text
   http://Shawns-MacBook-Pro.local:8088/mobile/
   ```
   *(Or use your Mac's local IP address, e.g., `http://192.168.x.x:8088/mobile/`.)*
3. Tap **Sensors** at the bottom, turn **Simulator Mode** **OFF**, and tap **Pair BLE** for your **Kurt Kinetic Smart Control** and **Garmin Fenix 6 Pro** (*Broadcast Heart Rate* mode).
   - Your **Fenix 6 Pro** continues recording your ANT+ cadence sensor natively, and if your Kurt Kinetic broadcasts trainer cadence over FTMS/CPS, the HUD displays it automatically too.

### Option B — Zero-Server Permanent Hosting (GitHub Pages / Static HTTPS)

Because `mobile/` has zero backend dependencies and includes an offline Service Worker (`sw.js`), you can host the `mobile/` folder on **GitHub Pages** (or any static HTTPS host). Open the HTTPS URL once in **Bluefy** on your iPhone 17 / iPad, and it works offline in the garage even when your Mac is completely shut down.

## Quick Start (Mac Desktop / Garage TV)

```bash
# Start the local desktop server (use --port 8088 if 8000 is busy)
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8088
```

Open **http://127.0.0.1:8088** in Safari, Chrome, or Arc (and mirror to your garage TV if desired).

## Setting Up ANT+ on macOS (USB ANT+ Dongle)

Macs do not include a built-in ANT+ radio. To connect your ANT+ cadence sensor (or ANT+ HR / FE-C trainer) directly to your Mac:

1. Plug in a standard **USB ANT+ dongle** (e.g., Garmin USB-m, CYCPLUS, Coospo, or Dynastream USB2 stick — USB VID `0x0FCF`).
2. Install `libusb` once via Homebrew so `pyusb` can communicate with the stick:
   ```bash
   brew install libusb
   ```
3. In the app, open **Sensors & Profile**, toggle **Simulator Mode** **OFF**, and confirm the **ANT+ USB Radio** banner shows the dongle as ready.

> **No ANT+ dongle plugged in?** No problem — the app degrades gracefully and continues scanning and pairing all Bluetooth sensors normally.

## Pairing Your Garage Hardware

1. Open **Sensors & Profile** and toggle **Simulator Mode** **OFF**.
2. **Kurt Kinetic Smart Control**: Ensure wall power is plugged in, spin the rear wheel briefly to wake BLE, and close Zwift/Kinetic Fit if open on another device.
3. **Garmin Fenix 6 Pro**: Open **Settings > Sensors & Accessories > Wrist Heart Rate > Broadcast Heart Rate** (broadcasts over both BLE and ANT+).
4. **ANT+ / BLE Cadence Sensor**: Spin the cranks 2–3 times to wake the sensor.
5. Click **Scan BLE & ANT+ Sensors** and assign each discovered device (`[BLE]` or `[ANT+]`) to **Trainer**, **HR**, and **Cadence**.

> **macOS Bluetooth Permission Note:** On first BLE scan, macOS may prompt you to allow Bluetooth access for Terminal/Python under **System Settings > Privacy & Security > Bluetooth**.

## Running Tests & Linting

```bash
.venv/bin/pytest -v
.venv/bin/ruff check app tests
```
