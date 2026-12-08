# Altair Mission Control — v0.1

Local dashboard for the ALTAIR v1.2 ground station. This is a first runnable testing candidate, not a flight-qualified release.

## Windows setup

1. Extract the entire folder. Install Python 3.11 or newer (64-bit), including the Python launcher, if needed.
2. Run `setup.bat` once with internet access. It creates a local Python environment and installs FastAPI, Uvicorn and PySerial. No Node.js is needed.
3. Run `start.bat`. Keep the server terminal open. The browser opens at http://127.0.0.1:8765. Use only one server instance at a time.
4. Upload the v1.2 ground receiver sketch with `DASHBOARD_MODE = ALTAIR`. Close Arduino Serial Monitor and Hexstar before connecting. The receiver uses 115200 baud. Do not change the working flight sketch.
5. Choose the ground station COM port (e.g. COM7), then Connect. The connection creates a new recorded session; a USB interruption keeps the same session open and retries automatically. Disconnect ends the session. Use Demo without hardware to test the UI.
6. Open Missions to review, rename, replay or export any saved session. CSV includes original standard-pressure altitude, receiver metadata and session sequence counters; the calibrated launch-relative altitude is computed in the UI from the pressure baseline stored in mission.json.

The application works offline after installation. Data is in `data/missions.sqlite3` (SQLite WAL mode). Do not delete the data folder. To back it up, stop the server first or use the ZIP export. The server binds to loopback only. Closing the browser does not stop a running backend. Closing the backend ends the session; after a crash, committed records remain and the next startup marks any previously open session as interrupted. No automatic archive deletion.

## Protocol

Exactly matches `Altair_Ground_Station.ino` and `Protocol.h` from v1.2. A complete telemetry update is a 14-field legacy CSV followed by M (metadata), C (camera) and R (RSSI/SNR). B is a flight boot/reset notice, I is a hexadecimal thumbnail chunk, and # is a receiver notice. Incomplete/malformed groups are not promoted to live telemetry; their decoded raw lines are still logged. `nan` becomes a missing value. The team filter defaults to ID 9. The dashboard does not command the CanSat, and does not change RF settings.

## Features and limitations

- Live environmental, IMU, RF and voltage graphs; time range and enlarged charts; sensor validity and last known status; launch pressure baseline; manual mission events; telemetry inspector with pause/copy; raw serial diagnostics.
- USB discovery and reconnect use the device serial number when available, otherwise the original COM port and reported device identifiers. Hardware-specific behavior must be validated on the flight laptop. USB and RF signal loss are separate states. Missing sequences count gaps between received packets; packets before the first observation or after the last cannot be inferred.
- Camera-link status and counters are reported by firmware; absence of a link does not mean the camera has stopped local capture. Firmware does not expose the exact UART direction. Thumbnails are reconstructed from stored chunks by full camera boot ID and image number, with offset/length checks and JPEG start/end markers. Image content itself is not cryptographically verified. Missing chunks remain incomplete. Full-resolution SD photographs and sensor backups are not imported by this version; keep those files independently.
- The vehicle is a procedural perspective-styled Canvas illustration, not the final CAD or a full 3D digital twin. Tilt is estimated from acceleration; absolute yaw is unavailable. It is not a reliable attitude solution during flight acceleration. Gyro resolution is 2 degrees/s on the radio protocol. Supply rail is not a battery percentage. GPS is unused.
- The UI uses local HTML/CSS/JavaScript and Canvas (no React, Vite, Recharts or Three.js dependency). This reduces setup and keeps the first version independently runnable in an offline environment. The planned framework/CAD enhancement can be evaluated after hardware validation.
- Live charts keep the latest 1800 packets unless All is selected; archive review loads the complete session. Replay steps through recorded packets at a fixed rate, not original real-time cadence. Very large sessions may need pagination in a later version.

## Tests

`python -m pip install pytest httpx` (inside the environment), then `python -m pytest -q tests`.

Eight automated tests cover the supplied frame, malformed records, NaN, thumbnail assembly/duplicates, SQLite persistence after reopening, demo API and exports, sequence wrap/gaps, and simulated USB reconnect. JavaScript syntax checked with Node. Browser UI smoke-tested with Chromium using a local bridge to the FastAPI TestClient (the environment blocks localhost browser navigation). Real PySerial/CH340 connection, Windows batch scripts, actual browser WebSocket delivery, physical radio/camera integration and long-duration endurance have not been tested here.
