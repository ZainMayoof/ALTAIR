# Sources

## Supplied project material

- `CANSAT.zip`: ten Arduino sketches, organized here into firmware, diagnostics and experiments. Folder and sketch names are preserved.
- Wiring image: retained as `images/proposed-wiring.png`, with unresolved power and interface assumptions documented in [hardware](hardware.md).
- Second attached image: a blank navy background with no technical content; omitted.

## Manuals consulted

| Document | Revision | Used for |
| --- | --- | --- |
| Hexstar CanSat: Datasheet, User Manual, Integration Guide | 1.1, 25 October 2026 | Pages 9-16: wiring, power, sensors, radio and telemetry; pages 17-22: operation and checks; pages 23-25: reference firmware |
| CanSat Mission Control: Dashboard User Guide | 1.0, 26 October 2026 | Pages 3-4 and 10-12: browser/receiver workflow; pages 13-21: data interpretation and camera workflow; pages 22-26: exports, retention and checks |

The manuals were supplied locally as `Hexstar_CanSat_Datasheet_User_Manual_Rev1.1 (1).pdf` and `Hexstar-Mission-Control-User-Guide.pdf`. They remain vendor reference documents and are not redistributed here. Use the team's copies for illustrations and the complete operating instructions. The ESP32-CAM Mission Payload manual referenced by the dashboard guide was not supplied.

## Differences from the manuals

- The archive's flight loop uses a millisecond scheduler rather than the reference listing's one-second delay.
- USB flight output has 13 fields; LoRa adds the ID as field 14. The detailed CanSat manual agrees, despite its introductory wording about the same line being printed.
- The source calibrates acceleration to approximately zero in its startup pose. The dashboard guide's raw 1 g at rest explanation does not describe that processed output.
- The ground receiver forwards payload only, without RSSI or SNR.
- The camera experiment uses station Wi-Fi and a JPEG endpoint, not the vendor access-point camera workflow.

Additional manufacturer and library references are linked at the end of [hardware](hardware.md). No vendor range, accuracy or dashboard demonstration is presented as a measured ALTAIR result.
