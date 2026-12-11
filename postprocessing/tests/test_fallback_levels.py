"""Drop-day fallback levels, on SYNTHETIC runs built from the main-branch Mission Control export.

A: telemetry and SD camera photos (with the camera's metadata.csv and a clock photo).
B: telemetry and radio thumbnails only. C: telemetry with humidity, no images or thumbnails.
D: as C with the DHT11 reading nan throughout. E: no telemetry at all, only the flight log
and a ground transect. Every level must run end to end and say "not measured" where data is
missing. The ZIP is made by tests/make_mission_control_main_zip.py.
"""

import io
import json
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pytest
import yaml

from altair_post import intake
from altair_post.contracts import CSV_COLUMNS, IMAGE_KEYS

ZIP = Path(__file__).parent / "data" / "altair_mission_control_main_demo_SYNTHETIC.zip"
CRITERIA = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "R1", "G1"]
TRANSECT = ("time_utc,lat,lon,site_type,temp_c,rh_pct,surface_ir_c,instrument,note\n"
            "2026-12-11T07:30:00Z,26.2472,50.5818,reclaimed,24.1,60,30.2,SYNTHETIC,\n"
            "2026-12-11T07:40:00Z,26.2400,50.5700,original,23.5,62,,SYNTHETIC,\n")


def level_zip(level):
    """The export as bytes, changed for a fallback level."""
    source = zipfile.ZipFile(ZIP)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            data = source.read(item)
            if level in "CD" and item.filename.startswith("thumbnails/"):
                continue
            if level in "CD" and item.filename == "thumbnail_manifest.json":
                data = b"[]"
            if level == "D" and item.filename == "telemetry.csv":
                frame = pd.read_csv(io.BytesIO(data))
                frame["humidity"] = float("nan")
                data = frame.to_csv(index=False).encode()
            target.writestr(item, data)
    return out.getvalue()


def sd_photos():
    """SYNTHETIC SD camera files: three textured photos, the camera's metadata.csv, a flight log
    whose clock photo (IMG_0001, camera clock 5000 ms) showed 05:10:05 UTC."""
    rng = np.random.default_rng(1)
    files, rows = [], []
    for number, ms in [(1, 5000), (2, 112000), (3, 114000)]:
        picture = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)
        name = f"IMG_{number:04d}.jpg"
        files.append(("image", name, cv2.imencode(".jpg", picture)[1].tobytes()))
        rows.append(f"{name},{ms},{ms},1000,auto")
    log = "filename,boot_ms,mission_ms,size_bytes,mode\n" + "\n".join(rows) + "\n"
    flight_log = yaml.safe_dump({"camera_sync": {"file": "IMG_0001.jpg", "utc": "2026-12-10T05:10:05Z",
                                                 "uncertainty_s": 1}})
    return [*files, ("camera_log", "metadata.csv", log.encode()),
            ("flight_log", "flight_log.yaml", flight_log.encode())]


def uploads(level):
    if level == "A":
        return [("mission_zip", "export.zip", level_zip("A")), *sd_photos()]
    if level == "E":
        log = yaml.safe_dump({"build": "B", "notes": "SYNTHETIC level E"}).encode()
        return [("flight_log", "flight_log.yaml", log), ("transect", "transect.csv", TRANSECT.encode())]
    return [("mission_zip", "export.zip", level_zip(level))]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Each level processed once through the add-run code path, in one temp folder."""
    from conftest import ROOT
    from altair_post.config import load_config
    base = tmp_path_factory.mktemp("levels")
    config = load_config(ROOT / "config.yaml")
    config["paths"] = {name: base / name for name in config["paths"]}
    config["paths"]["runs"].mkdir()
    done = {}
    for level in "ABCDE":
        run_id = f"LEVEL-{level}"
        intake.save_run(run_id, uploads(level), config)
        ok, log = intake.process_run(run_id, config)
        dashboard = config["paths"]["dashboard"]
        done[level] = {"ok": ok, "log": log, "run_id": run_id,
                       "scorecard": pd.read_csv(config["paths"]["tables"] / run_id / "scorecard.csv"),
                       "manifest": json.loads((dashboard / "manifest.json").read_text(encoding="utf-8")),
                       "images": json.loads((dashboard / "images.json").read_text(encoding="utf-8"))
                       if (dashboard / "images.json").exists() else [],
                       "flight": json.loads((dashboard / "flight.json").read_text(encoding="utf-8")),
                       "findings": (dashboard / "explorer" / "findings.json").read_text(encoding="utf-8")
                       if (dashboard / "explorer" / "findings.json").exists() else None}
    return config, done


@pytest.mark.parametrize("level", list("ABCDE"))
def test_every_level_runs_end_to_end(runs, level):
    _, done = runs
    found = done[level]
    assert found["ok"], found["log"]
    assert "Traceback" not in found["log"]


@pytest.mark.parametrize("level", list("ABCDE"))
def test_scorecard_lists_every_criterion_with_a_reason_when_missing(runs, level):
    card = runs[1][level]["scorecard"]
    assert list(card.columns) == CSV_COLUMNS["scorecard.csv"]
    assert card["id"].tolist() == CRITERIA
    missing = card[card["status"] == "not measured"]
    assert missing["reason"].fillna("").str.len().gt(0).all()


@pytest.mark.parametrize("level", list("BCDE"))
def test_satellite_result_is_the_same_as_level_a(runs, level):
    card = runs[1][level]["scorecard"].set_index("id")
    first = runs[1]["A"]["scorecard"].set_index("id")
    assert card.loc["S7"].fillna("").equals(first.loc["S7"].fillna(""))
    # The Evidence findings exist only where satellite outputs do; then they must match too,
    # apart from the CanSat finding (h2), which depends on the drop photos.
    found, base = runs[1][level]["findings"], runs[1]["A"]["findings"]
    if found is not None and base is not None:
        strip = lambda text: [f for f in json.loads(text) if f["id"] != "h2_cansat"]  # noqa: E731
        assert strip(found) == strip(base)


def test_level_a_photos_get_utc_times_and_heights(runs):
    config, done = runs
    index = pd.read_csv(config["paths"]["tables"] / "LEVEL-A" / "image_index.csv").set_index("file")
    assert (index["time_source"] == "camera log + clock photo").all()
    assert index.loc["IMG_0002.jpg", "height_m"] == pytest.approx(86, abs=6)  # SYNTHETIC: 112 s, 86 m
    assert len(done["A"]["images"]) == 3


@pytest.mark.parametrize("tool", ["label", "gcp"])
def test_hand_tools_skip_cleanly_without_images(runs, tool):
    from altair_post.georef import click_points
    from altair_post.surfaces import label_tool
    config, _ = runs
    run = label_tool if tool == "label" else click_points
    with pytest.raises(FileNotFoundError, match="not measured: no images"):
        run("LEVEL-C", "IMG_0001.jpg", config)


def test_level_b_thumbnails_get_heights_from_the_camera_counter(runs):
    config, done = runs
    table = pd.read_csv(config["paths"]["tables"] / "LEVEL-B" / "thumbnail_index.csv")
    assert (table["time_source"] == "camera_counter_step").all()
    assert table["time_uncertainty_s"].between(1.0, 1.5).all()   # one packet interval, 1.2 s
    # SYNTHETIC truth: image 1 saved at 112 s (86 m), image 2 at 116 s (58 m), falling 7 m/s
    assert table["height_m"].tolist() == pytest.approx([86, 58], abs=6)
    images = done["B"]["images"]
    assert len(images) == 2 and all(set(IMAGE_KEYS) <= set(i) for i in images)
    assert all(i["time_source"] == "camera_counter_step" for i in images)


@pytest.mark.parametrize("level", list("CDE"))
def test_without_images_the_photo_list_is_empty(runs, level):
    done = runs[1][level]
    assert done["images"] == []
    card = done["scorecard"].set_index("id")
    assert card.loc["S1", "status"] == "not measured"
    assert card.loc["S6", "status"] == "not measured"


def test_level_d_humidity_is_reported_not_measured(runs):
    config, _ = runs
    windows = pd.read_csv(config["paths"]["tables"] / "LEVEL-D" / "environment_windows.csv")
    humidity = windows[windows["quantity"] == "rh_pct"]
    assert not humidity.empty and (humidity["status"] != "accepted").all()
    assert humidity["median"].isna().all()


def test_level_e_has_no_telemetry_but_keeps_the_transect(runs):
    config, done = runs
    flight = done["E"]["flight"]
    assert flight["kind"] == "no_telemetry" and flight["flight_detected"] is False
    assert flight["descent_rate_ms"]["value"] is None
    card = done["E"]["scorecard"].set_index("id")
    assert card.loc["R1", "status"] == "not measured" and card.loc["S4", "status"] == "not measured"
    assert card.loc["G1", "status"] == "not met"         # no vegetated or waterfront stop
    stops = pd.read_csv(config["paths"]["tables"] / "LEVEL-E" / "transect_stops.csv")
    assert len(stops) == 2
