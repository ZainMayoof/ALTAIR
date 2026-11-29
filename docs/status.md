# Status and validation

Reviewed on 29 November 2026. The uploaded archive contains ten sketches and no test logs, captured frames, flight records or build manifest. A sketch named TEST is a diagnostic tool, not a passed test.

## Implemented in source

- Nano sensor reads, startup IMU offset calibration, filtering and CSV output.
- LoRa downlink at 433 MHz and a receiver-to-serial bridge.
- Separate sensor and radio diagnostics.
- An ESP32-CAM Wi-Fi JPEG preview and PSRAM inspection sketch.

## Proposed or absent

- MLX90640 acquisition, thermal processing and calibration.
- SD image or telemetry storage.
- Nano-to-ESP32 UART protocol and synchronized capture.
- The vendor camera's access-point/photo-download workflow.
- A repository-hosted Mission Control application.

## Review performed

The source files were inspected against the two supplied manuals and the wiring image. Sketch folder names were retained for Arduino compatibility. The camera's embedded Wi-Fi credentials were replaced with an ignored local header and a placeholder example. All other uploaded sketch contents were preserved. The blank decorative image was omitted. No third-party manual PDFs or unrelated download files were republished.

The environment did not provide Arduino CLI or attached boards, so no compilation, upload, sensor, radio, dashboard or flight test was performed. Static structure and documentation link checks do not establish hardware readiness.

## Validation to record

| Check | Evidence needed | Current result |
| --- | --- | --- |
| Compile all usable sketches | Board/core/library versions, build log, flash and RAM usage | Not run |
| Power and logic | Fitted board revisions, rail measurements, regulator temperature and peak-load readings | Not run |
| Sensors | Reference measurements, startup calibration and disconnected-sensor behavior | Not run |
| GPS | Outdoor fix, freshness and interruption log | Not run |
| Radio | Raw 14-field packets, range, loss and approved operating settings | Not run |
| Dashboard | View frame comparison, live session and exported CSV | Not run |
| Camera | PSRAM output, repeated JPEG captures and power stability | Not run |
| Integrated payload | Proven SD/thermal pin allocation, power budget and combined-load tests | Not implemented |

Before flight, also inspect retention, fasteners, recovery attachment and antenna mounting using the kit manual and event requirements. Do not describe the proposed payload as flight-tested without recorded results.
