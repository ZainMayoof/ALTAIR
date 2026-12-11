"""The packet order in config.yaml must match the flight firmware's printTelemetry().

Skipped when this folder is used on its own, without the firmware beside it.
"""

from pathlib import Path

import pytest

FIRMWARE = Path(__file__).resolve().parents[2] / "Code" / "CANSAT.ino"

# (field in config.yaml, text that identifies it inside printTelemetry())
MARKERS = [("temp_c", "temperature"), ("pressure_hpa", "pressure"),
           ("alt_firmware_m", "altitude"), ("gx_dps", "131.0f"),
           ("ax_g", "16384.0f"), ("lat", "latitude"), ("lon", "longitude"),
           ("rh_pct", "humidity"), ("rail_5v", "voltage")]


@pytest.mark.skipif(not FIRMWARE.exists(), reason="Code/CANSAT.ino (the kit firmware) is not beside this folder; main now has Altair_Flight_v1.2")
def test_serial_fields_follow_the_firmware(config):
    text = FIRMWARE.read_text(encoding="utf-8")
    start = text.index("void printTelemetry")
    body = text[text.index("{", start):text.index("\nvoid setup")]
    in_firmware = [name for name, marker in sorted(MARKERS, key=lambda m: body.index(m[1]))]

    fields = config["ingest"]["serial_fields"]
    in_config = [name for name, _ in MARKERS if name in fields]
    in_config.sort(key=fields.index)
    assert in_firmware == in_config, "CANSAT.ino and ingest.serial_fields disagree"
    # the three gyro values come before the three acceleration values, then lat/lon
    assert fields.index("gz_dps") < fields.index("ax_g") < fields.index("lat")
    assert fields[-1] == "radio_id" and '",9"' in text  # id appended over LoRa only


# The flight firmware v1.2 on main (Altair_Flight_v1.2/). Read only: never changed from here.
PROTOCOL = Path(__file__).resolve().parents[2] / "Altair_Flight_v1.2" / "Altair_Flight_Nano" / "Protocol.h"


@pytest.mark.skipif(not PROTOCOL.exists(), reason="Altair_Flight_v1.2 is not beside this folder")
def test_radio_id_matches_flight_firmware(config):
    import re

    text = PROTOCOL.read_text(encoding="utf-8")
    team = int(re.search(r"TEAM_ID\s*=\s*(\d+)", text).group(1))
    assert config["ingest"]["expected_radio_id"] == team, "config ingest.expected_radio_id differs from Protocol.h TEAM_ID"
