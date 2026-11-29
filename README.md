# ALTAIR

ALTAIR is a CanSat project built around the Hexstar Arduino Nano platform. The flight sketch reads environmental sensors, GPS and motion data, then sends telemetry to a LoRa ground receiver. This repository contains the supplied firmware, diagnostic sketches and an ESP32-CAM experiment.

## Project status

| Part | What is present | Verification |
| --- | --- | --- |
| Flight telemetry | BMP180, DHT11, MPU6050 and GPS reads; 433 MHz LoRa transmission | Source reviewed; no supplied bench or flight logs |
| Ground station | LoRa packets forwarded to USB serial at 9600 baud | Source reviewed; dashboard connection not tested here |
| Sensor diagnostics | Individual DHT, IMU and radio checks; combined sensor output | Test programs, not evidence of passed tests |
| Camera experiment | ESP32-CAM JPEG preview over an existing Wi-Fi network | Source reviewed; capture not hardware-verified |
| Thermal imaging, SD storage and Nano-camera integration | Proposed in the wiring diagram | Not implemented in the supplied code |

No hardware test results are claimed by this repository. See [status and validation](docs/status.md) for the remaining checks.

## Files

| Directory | Contents |
| --- | --- |
| `firmware/CANSAT/` | Main Arduino Nano flight sketch |
| `firmware/GROUND_STATION/` | Plain CSV LoRa receiver for the ground station |
| `diagnostics/` | Standalone sensor and radio checks |
| `experiments/` | ESP32 camera and PSRAM sketches, plus an empty camera placeholder |
| `docs/` | Setup, wiring review, telemetry format and project status |

## Getting started

1. Read the [wiring and power review](docs/hardware.md) before connecting the boards. The supplied diagram includes proposed additions and is not an approved assembly schematic.
2. Install the board packages and libraries in [setup](docs/setup.md).
3. Open `firmware/CANSAT/CANSAT.ino` for the Nano and `firmware/GROUND_STATION/GROUND_STATION.ino` for the receiver. Upload each sketch to its own board.
4. Fit the radio antennas, keep the CanSat still during startup calibration, and inspect receiver output at 9600 baud. The radio packet has 14 fields; the flight board's USB output has 13.
5. Follow the [Mission Control procedure](docs/setup.md#mission-control) and check a real packet before relying on dashboard readings.

The camera experiment is separate. Its setup and private Wi-Fi configuration are described in [setup](docs/setup.md#camera-experiment).

## Documentation

- [Wiring and power](docs/hardware.md)
- [Build and operation](docs/setup.md)
- [Telemetry fields and limitations](docs/telemetry.md)
- [Implemented features, proposed work and validation](docs/status.md)
- [Sources and manual revisions](docs/references.md)

The documentation uses the supplied Hexstar CanSat manual (Rev 1.1) and Mission Control guide (Rev 1.0), checked against the actual uploaded sketches. Where they differ, the code's behavior is stated explicitly. The Hexstar dashboard is an external service; its source and access credentials are not part of this repository.
