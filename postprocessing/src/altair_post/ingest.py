"""Read one run folder and produce one tidy table, telemetry_clean.csv.

There is one small "adapter" per data source. Each adapter returns the same
column names, so the rest of the pipeline does not care which build flew.
Raw files are only ever read.
"""

import json
import math
import re

import numpy as np
import pandas as pd
import yaml

from .contracts import TELEMETRY_COLUMNS as CONTRACT
from .provenance import write_meta

# Extra columns kept after the contract columns. Empty if the source lacks them.
EXTRA = ["battery_percent_raw", "lat_raw", "lon_raw", "radio_id", "heading_deg",
         "image_count", "battery_v", "boot", "flight_ms", "flags", "images_failed", "camera_boot"]

MISSION_CONTROL_NAMES = {
    "temperature": "temp_c", "humidity": "rh_pct", "pressure": "pressure_hpa",
    "altitude": "alt_firmware_m", "ax": "ax_g", "ay": "ay_g", "az": "az_g",
    "gx": "gx_dps", "gy": "gy_dps", "gz": "gz_dps", "latitude": "lat",
    "longitude": "lon", "batteryVoltage": "rail_5v",
    "batteryPercent": "battery_percent_raw", "packet_no": "packet_id",
}
# Export of our own Altair Mission Control (Altair_Mission_Control on the mission-control branch),
# firmware v1.2. Columns follow protocol.py there. team is the CanSat id (TEAM_ID in the
# firmware's Protocol.h); the id we expect is ingest.expected_radio_id in config.yaml.
ALTAIR_NAMES = {
    "temperature": "temp_c", "humidity": "rh_pct", "pressure": "pressure_hpa",
    "altitude": "alt_firmware_m", "ax": "ax_g", "ay": "ay_g", "az": "az_g",
    "gx": "gx_dps", "gy": "gy_dps", "gz": "gz_dps", "latitude": "lat",
    "longitude": "lon", "vcc": "rail_5v", "team": "radio_id", "images_saved": "image_count",
}
ALTAIR_REQUIRED = ["received_at", "sequence", "boot", "flight_ms", "pressure", "temperature"]
SD_NAMES = {
    "packet_no": "packet_id", "temp_C": "temp_c", "humidity_%": "rh_pct",
    "pressure_hPa": "pressure_hpa", "altitude_m": "alt_firmware_m", "ax": "ax_g",
    "ay": "ay_g", "az": "az_g", "gx": "gx_dps", "gy": "gy_dps", "gz": "gz_dps",
    "heading_deg": "heading_deg", "image_count": "image_count",
    "battery_V": "battery_v",
}
# A line saved by our recorder starts with the time the laptop received it.
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT")
# Our ground receiver (LoRaReceiver.ino) prints: Received: <packet> | RSSI: -69 dBm
# Both ends are optional, so a bare packet is still read.
RECEIVER = re.compile(r"(?:Received:\s*)?(?P<packet>.*?)"
                      r"(?:\s*\|\s*RSSI:\s*(?P<rssi>-?\d+)\s*dBm)?")


def _require(table, columns, path):
    missing = [c for c in columns if c not in table.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")


def read_mission_control(path):
    raw = pd.read_csv(path)
    _require(raw, ["time", "temperature", "pressure"], path)
    table = raw.rename(columns=MISSION_CONTROL_NAMES)
    table["time_utc"] = pd.to_datetime(table.pop("time"), utc=True, format="ISO8601")
    return table


def is_altair_export(path):
    """True if this telemetry.csv came from Altair Mission Control rather than Hexstar."""
    header = pd.read_csv(path, nrows=0).columns
    return "sequence" in header and "received_at" in header


def read_altair_mission_control(path):
    """Altair Mission Control export. Gives a real packet counter and an onboard clock.

    time_utc is when the receiving laptop got the packet (its clock), not when the sensor read.
    t_rel_s uses the onboard flight_ms when there is one boot, so spacing between packets does
    not include radio delay. After a reset (several boots) the laptop's receive time is used.
    packet_id is the firmware sequence, continued across a reset so a reset is not counted as loss.
    """
    raw = pd.read_csv(path)
    _require(raw, ALTAIR_REQUIRED, path)
    raw = raw.drop_duplicates(subset=["boot", "sequence"]).sort_values(["received_at"], kind="stable")
    table = raw.rename(columns=ALTAIR_NAMES)
    table["time_utc"] = pd.to_datetime(table.pop("received_at"), unit="s", utc=True)
    table["flight_ms"] = unwrap_ms(table["flight_ms"], table["boot"])
    boots = table["boot"].nunique()
    if boots == 1:
        table["t_rel_s"] = (table["flight_ms"] - table["flight_ms"].min()) / 1000.0
    offset, ids = 0, pd.Series(index=table.index, dtype=float)
    for boot, part in table.groupby("boot", sort=False):
        ids.loc[part.index] = part["sequence"] + offset
        offset += int(part["sequence"].max()) + 1
    table["packet_id"] = ids
    table.attrs["boots"] = boots
    return table


def unwrap_ms(ms, boot):
    """The onboard clock is a 32-bit millisecond count that wraps to 0 after about 49.7 days.

    Within one boot a backward jump of more than half the range is a wrap, so 2**32 is added
    from there on. A new boot starts its own count and is never joined to the last one.
    """
    ms = pd.to_numeric(ms, errors="coerce").astype(float)
    out = ms.copy()
    for _, part in ms.groupby(boot, sort=False):
        wraps = (part.diff() < -2 ** 31).cumsum()
        out.loc[part.index] = part + wraps * 2 ** 32
    return out


def radio_id_check(table, config):
    """How many packets carry a CanSat id other than the one expected. Nothing is dropped."""
    expected = config["ingest"].get("expected_radio_id")
    ids = pd.to_numeric(table.get("radio_id"), errors="coerce") if "radio_id" in table else None
    if ids is None or ids.isna().all():
        return {"expected": expected, "seen": [], "other": None,
                "note": "not measured: this source has no CanSat id"}
    seen = sorted(int(i) for i in ids.dropna().unique())
    if expected is None:
        return {"expected": None, "seen": seen, "other": None,
                "note": "not checked: ingest.expected_radio_id is not set"}
    other = int((ids.notna() & (ids != expected)).sum())
    return {"expected": int(expected), "seen": seen, "other": other,
            "note": None if not other else f"{other} packets carry another id; kept, check the radio setup"}


def read_telemetry_csv(path):
    """(table, source name) for a telemetry.csv of either known format."""
    if is_altair_export(path):
        return read_altair_mission_control(path), "altair_mission_control"
    return read_mission_control(path), "mission_control"


def read_mission_file(folder, names):
    """What the Altair Mission Control export says about the session. Counts and markers only."""
    info = {}
    path = folder / names["mission_file"]
    if path.exists():
        found = json.loads(path.read_text(encoding="utf-8"))
        info.update(name=found.get("name"), started=found.get("started"), ended=found.get("ended"),
                    baseline_hpa=found.get("baseline"))
    events = folder / names["events_file"]
    if events.exists():
        info["events"] = [{"at": e["at"], "kind": e["kind"], "detail": e.get("detail", "")}
                          for e in json.loads(events.read_text(encoding="utf-8"))]
    return info or None


def read_sd_log(path, flight_log):
    raw = pd.read_csv(path)
    _require(raw, ["time_ms", "pressure_hPa", "temp_C"], path)
    table = raw.rename(columns=SD_NAMES)
    seconds = table.pop("time_ms") / 1000.0
    table["t_rel_s"] = seconds - seconds.min()
    # The SD log has no clock. UTC is known only if the team recorded a sync.
    zero = flight_log.get("sd_clock_zero_utc")
    if zero:
        table["time_utc"] = pd.to_datetime(zero, utc=True) + pd.to_timedelta(seconds, "s")
    else:
        table["time_utc"] = pd.Series(pd.NaT, index=table.index, dtype="datetime64[ns, UTC]")
    return table


def parse_line(line, fields, pressure_range):
    """One raw telemetry line as a dictionary, or None if it is not telemetry.

    fields is the order set in config.yaml. The last field (radio id) is optional.
    A leading UTC time is read if the recorder added one, and the signal strength
    if our receiver printed it. A line without a pressure inside pressure_range
    is rejected: it is probably in another order.
    """
    when = pd.NaT
    first, comma, rest = line.partition(",")
    if comma and STAMP.match(first.strip()):
        when = pd.to_datetime(first.strip(), utc=True, errors="coerce")
        line = rest
    found = RECEIVER.fullmatch(line.strip())
    parts = [p.strip() for p in found["packet"].split(",")]
    if len(parts) not in (len(fields) - 1, len(fields)):
        return None
    try:
        values = [float(p) if p else math.nan for p in parts[:len(fields) - 1]]
    except ValueError:
        return None
    row = dict(zip(fields, values))
    row[fields[-1]] = parts[-1] if len(parts) == len(fields) else None
    low, high = pressure_range
    if not low <= row["pressure_hpa"] <= high:  # a missing value (nan) fails too
        return None
    row["time_utc"] = when
    if found["rssi"]:
        row["rssi"] = float(found["rssi"])
    return row


def read_serial(path, fields, pressure_range):
    """Raw lines. Times exist only if the recorder added them: none are assumed."""
    rows, skipped = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        row = parse_line(line, fields, pressure_range)
        if row is None:
            skipped += bool(line.strip())
        else:
            rows.append(row)
    if not rows:
        raise ValueError(f"{path.name}: no readable telemetry lines")
    table = pd.DataFrame(rows)
    table["time_utc"] = pd.to_datetime(table["time_utc"], utc=True)
    table.attrs["skipped_lines"] = skipped
    return table


def tidy(table, run_id, timezone):
    """Shared clean-up for every source."""
    table = table.copy()
    if table["time_utc"].notna().any():
        table = table.sort_values("time_utc", kind="stable").reset_index(drop=True)
        if "t_rel_s" not in table:
            table["t_rel_s"] = (table["time_utc"] - table["time_utc"].min()).dt.total_seconds()
    for column in CONTRACT + EXTRA:
        if column not in table:
            table[column] = np.nan
    table["run_id"] = run_id
    table["time_local"] = table["time_utc"].dt.tz_convert(timezone)

    numeric = ["temp_c", "rh_pct", "pressure_hpa", "alt_firmware_m", "ax_g", "ay_g",
               "az_g", "gx_dps", "gy_dps", "gz_dps", "lat", "lon", "rail_5v",
               "rssi", "snr"]
    for column in numeric:
        table[column] = pd.to_numeric(table[column], errors="coerce").astype(float)

    # GPS reads exactly 0, 0 until the first fix: that is "no data", not a place.
    table["lat_raw"], table["lon_raw"] = table["lat"], table["lon"]
    no_fix = (table["lat"] == 0) & (table["lon"] == 0)
    table.loc[no_fix, ["lat", "lon"]] = np.nan
    return table[CONTRACT + EXTRA]


def run_folder(run_id, config):
    folder = config["paths"]["runs"] / run_id
    if not folder.is_dir():
        raise FileNotFoundError(f"run folder not found: {folder}")
    return folder


def count_files(folder):
    """Number of files in a folder, or None if the folder does not exist."""
    if not folder.is_dir():
        return None
    return sum(1 for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))


def load_run(run_id, config):
    """Return (table, info) for one run without writing anything."""
    folder = run_folder(run_id, config)
    names = config["ingest"]

    flight_log, inputs = {}, []
    log_path = folder / names["flight_log_file"]
    if log_path.exists():
        flight_log = yaml.safe_load(log_path.read_text(encoding="utf-8")) or {}
        inputs.append(log_path)

    def first(candidates):
        return next((folder / n for n in candidates if (folder / n).exists()), None)

    sd = first(names["sd_log_files"])
    radio = first(names["mission_control_files"])
    serial = first(names["serial_files"])
    if sd:  # preferred: nothing is lost in the radio link
        source, path, table = "sd_log", sd, read_sd_log(sd, flight_log)
    elif radio:
        table, source = read_telemetry_csv(radio)
        path = radio
    elif serial:
        source, path = "serial_lines", serial
        table = read_serial(serial, names["serial_fields"], names["serial_pressure_hpa"])
    elif any((folder / n).exists() for n in (names["flight_log_file"], config["transect"]["file"])):
        # Fallback level E: the radio failed and the CanSat was lost. The run holds only the
        # flight log and maybe a ground transect; every telemetry result is "not measured".
        source, path = "none", None
        table = pd.DataFrame({"time_utc": pd.Series([], dtype="datetime64[ns, UTC]")})
    else:
        raise FileNotFoundError(f"no telemetry file in {folder}")
    if path is not None:
        inputs.insert(0, path)

    session_images = session_packets = None
    session_path = folder / names["session_file"]
    if session_path.exists():
        # Only counts are read; names and email addresses are never copied.
        session = json.loads(session_path.read_text(encoding="utf-8")).get("session", {})
        session_images = session.get("imageCount")
        session_packets = session.get("telemetryCount")
        inputs.append(session_path)

    mission = read_mission_file(folder, names)
    if mission:
        inputs += [p for p in (folder / names["mission_file"], folder / names["events_file"]) if p.exists()]
    info = {
        "mission_control": mission,
        "run_id": run_id,
        "source": source,
        "inputs": inputs,
        "flight_log": flight_log,
        "skipped_lines": table.attrs.get("skipped_lines", 0),
        "session_images": session_images,
        "session_packets": session_packets,
        "image_files": count_files(folder / names["images_dir"]),
        "thumbnail_files": count_files(folder / names["thumbnails_dir"]),
    }
    table = tidy(table, run_id, config["timezone"])
    info["radio_id"] = radio_id_check(table, config)
    return table, info


def write_table(table, info, config):
    folder = config["paths"]["processed"] / info["run_id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "telemetry_clean.csv"
    out = table.copy()
    for column in ["time_utc", "time_local"]:
        out[column] = out[column].map(
            lambda t: t.isoformat(timespec="milliseconds") if pd.notna(t) else "")
    out.to_csv(path, index=False)
    write_meta(path, info["inputs"],
               {"source": info["source"], "timezone": config["timezone"]}, config)
    return path
