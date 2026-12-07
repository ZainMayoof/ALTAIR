"""Write a SYNTHETIC demonstration run, so every dashboard page has something to show.

Everything here is generated, nothing was measured. The run is marked with SYNTHETIC.json, so the
dashboard shows a "synthetic test data" banner. It imitates an Altair Mission Control export
(packet counter, onboard clock, RSSI) of a drop with a parachute that speeds up from rest.

    python scripts/seed_demo_run.py            # makes data/raw/runs/SEED-SYNTHETIC-DROP
    python -m altair_post all --run SEED-SYNTHETIC-DROP

An existing run folder is never overwritten.
"""

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent / "tests"))

from altair_post.config import load_config  # noqa: E402
from altair_post.twin.descent import distance  # noqa: E402
from synthetic_images import control_points, scene  # noqa: E402

RUN_ID = "SEED-SYNTHETIC-DROP"
RELEASE_M, TERMINAL_MS, GROUND_HPA = 120.0, 6.2, 1006.0
START = pd.Timestamp("2026-12-10T05:10:00Z")          # a made-up flight time
G, R_D = 9.81, 287.05


def telemetry(rng):
    ground_s, carry_s, hold_s = 60, 75, 15
    release_t = ground_s + carry_s + hold_s
    fall_s = 0.0
    t = 0.0
    while distance(t, TERMINAL_MS, G) < RELEASE_M:
        t += 0.01
    fall_s = t
    landing_t = release_t + fall_s
    clock = np.cumsum(np.r_[0, rng.normal(1.0, 0.05, int((landing_t + ground_s) / 1.0))])
    height = np.where(clock < ground_s, 0.0, np.interp(clock, [ground_s, ground_s + carry_s], [0, RELEASE_M]))
    height = np.where(clock >= ground_s + carry_s, RELEASE_M, height)
    fall = clock >= release_t
    height = np.where(fall, np.maximum(RELEASE_M - distance(clock - release_t, TERMINAL_MS, G), 0.0), height)
    temp = 29.5 - 0.0065 * height + rng.normal(0, 0.08, len(clock))
    pressure = GROUND_HPA * np.exp(-G * height / (R_D * (temp + 273.15))) + rng.normal(0, 0.03, len(clock))
    airborne = (clock > ground_s) & (clock < landing_t)
    spin = np.where(fall & (clock < landing_t), 40 + 25 * np.sin(clock / 2.3), 0.0)
    shock = np.where(np.abs(clock - landing_t) < 1.0, 1.6, 0.0)
    n = len(clock)
    table = pd.DataFrame({
        "received_at": START.timestamp() + clock + 0.35,
        "temperature": temp, "pressure": pressure,
        "altitude": 44330 * (1 - (pressure / 1013.25) ** 0.1903),
        "gx": np.round(rng.normal(0, 2, n) + spin * 0.3, 0), "gy": np.round(rng.normal(0, 2, n), 0),
        "gz": np.round(spin + rng.normal(0, 2, n), 0),
        "ax": rng.normal(0, 0.03, n) + shock, "ay": rng.normal(0, 0.03, n),
        "az": rng.normal(0, 0.03, n) + np.where(airborne & ~fall, 0.05, 0.0),
        "latitude": 26.24717, "longitude": 50.58178,
        "humidity": 52 + rng.normal(0, 0.6, n) - height * 0.01, "vcc": 4.9 - clock * 1e-4,
        "team": 9, "boot": 1, "sequence": np.arange(n), "sample": np.arange(n) * 2,
        "flight_ms": (clock * 1000).astype(int), "flags": 47,
        "images_saved": 0, "images_failed": 0,
        "rssi": np.round(-62 - height * 0.12 + rng.normal(0, 2.5, n)).astype(int),
        "snr": np.round(9.5 - height * 0.02 + rng.normal(0, 0.6, n), 1),
    })
    table["images_saved"] = np.clip(((clock - release_t) * 2).astype(int), 0, None) * (clock < landing_t) \
        + (clock >= landing_t) * int(fall_s * 2)
    lost = set(rng.choice(np.arange(5, n - 5), size=max(2, n // 35), replace=False).tolist())
    table = table[~table["sequence"].isin(lost)].reset_index(drop=True)
    table["received"] = np.arange(1, len(table) + 1)
    table["missing"] = (table["sequence"] - table["received"] + 1).clip(lower=0)
    table["duplicates"] = table["out_of_order"] = table["invalid"] = 0
    table["camera_boot"], table["camera_flags"], table["camera_age"] = 1, 0, 400
    table["backup_drops"] = table["uart_drops"] = 0
    table["session_received"], table["session_missing"] = table["received"], table["missing"]
    return table, release_t, landing_t, clock, height


def images(folder, release_t, landing_t, rng):
    folder.mkdir(parents=True)
    (folder.parent / "thumbnails").mkdir()
    names, times = [], []
    when = release_t + 1.0
    i = 0
    while when < landing_t - 0.5:
        stamp = START + pd.to_timedelta(when + 0.35, "s")
        picture = scene(seed=i)
        sky = np.linspace(0.8, 1.2, picture.shape[0])[:, None, None]
        picture = np.clip(picture * sky, 0, 255).astype(np.uint8)
        if i in (6, 13):
            picture = cv2.GaussianBlur(picture, (0, 0), 9)            # two deliberately soft frames
        name = f"{stamp:%Y%m%dT%H%M%S}.{stamp.microsecond // 1000:03d}Z.jpg"
        cv2.imwrite(str(folder / name), picture)
        if i % 5 == 0:
            small = cv2.resize(picture, (80, 60), interpolation=cv2.INTER_AREA)
            cv2.imwrite(str(folder.parent / "thumbnails" / f"1_{i}.jpg"), small,
                        [cv2.IMWRITE_JPEG_QUALITY, 40])
        names.append(name)
        times.append(when)
        i += 1
        when += 0.5
    return names


def main():
    config = load_config(HERE.parent / "config.yaml")
    folder = config["paths"]["runs"] / RUN_ID
    if folder.exists():
        sys.exit(f"{folder} already exists and is never overwritten. Delete it yourself to reseed.")
    rng = np.random.default_rng(7)
    table, release_t, landing_t, clock, height = telemetry(rng)
    folder.mkdir(parents=True)
    table.to_csv(folder / "telemetry.csv", index=False)
    names = images(folder / "images", release_t, landing_t, rng)
    (folder / "mission.json").write_text(json.dumps({
        "id": 1, "name": "Seeded synthetic drop", "source": "demo",
        "started": START.timestamp(), "ended": START.timestamp() + float(clock[-1]),
        "baseline": float(np.median(table["pressure"].iloc[5:50]))}, indent=2))
    (folder / "events.json").write_text(json.dumps([
        {"id": 1, "session": 1, "at": START.timestamp(), "kind": "start", "detail": "demo"},
        {"id": 2, "session": 1, "at": START.timestamp() + 135, "kind": "release", "detail": "Operator marker"},
        {"id": 3, "session": 1, "at": START.timestamp() + float(landing_t) + 0.4, "kind": "landing", "detail": "Operator marker"},
        {"id": 4, "session": 1, "at": START.timestamp() + float(clock[-1]), "kind": "stop", "detail": ""}], indent=2))
    (folder / "flight_log.yaml").write_text(
        "kind: drop\nrelease_height_m: 120\ncamera_pointing: down\n"
        "notes: SYNTHETIC seeded run. Nothing here was measured.\n")
    (folder / "SYNTHETIC.json").write_text(json.dumps({
        "synthetic": True, "generator": "scripts/seed_demo_run.py", "release_height_m": RELEASE_M,
        "terminal_speed_ms": TERMINAL_MS, "release_t_s": release_t, "landing_t_s": landing_t}, indent=2))
    middle = names[len(names) // 2]
    points = control_points(config, RUN_ID, middle, pixel_m=0.1)
    path = config["paths"]["labels"] / config["georef"]["gcp_file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    old = pd.read_csv(path) if path.exists() else None
    pd.concat([old, points]) if old is not None else points
    (pd.concat([old, points]) if old is not None else points).to_csv(path, index=False)
    print(f"wrote {folder} with {len(table)} packets and {len(names)} images; control points on {middle}")


if __name__ == "__main__":
    main()
