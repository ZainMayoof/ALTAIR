"""Drop-day additions on SYNTHETIC data: main-branch export, camera log times, two references."""

import io
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pytest
import yaml

from altair_post import environment, images, ingest, intake
from altair_post.pipeline import run_pipeline

ZIP = Path(__file__).parent / "data" / "altair_mission_control_main_demo_SYNTHETIC.zip"


def unpack(config, run_id="MC-MAIN"):
    folder = config["paths"]["runs"] / run_id
    folder.mkdir(parents=True)
    with zipfile.ZipFile(ZIP) as z:
        z.extractall(folder)
    return folder


def test_main_export_reads_with_team_2_and_camera_counter(config):
    unpack(config)
    table, info = ingest.load_run("MC-MAIN", config)
    assert info["source"] == "altair_mission_control"
    assert table["radio_id"].eq(2).all()
    assert info["radio_id"] == {"expected": 2, "seen": [2], "other": 0, "note": None}
    assert table["image_count"].max() == 2 and table["camera_boot"].eq(1).all()
    assert table["lat"].isna().all()                       # the firmware sends 0, 0: no GPS


def test_other_radio_id_is_counted_not_dropped(config):
    folder = unpack(config)
    frame = pd.read_csv(folder / "telemetry.csv")
    frame.loc[:4, "team"] = 9
    frame.to_csv(folder / "telemetry.csv", index=False)
    table, info = ingest.load_run("MC-MAIN", config)
    assert len(table) == len(frame) and info["radio_id"]["other"] == 5


def test_unset_radio_id_is_not_checked(config):
    unpack(config)
    config["ingest"]["expected_radio_id"] = None
    _, info = ingest.load_run("MC-MAIN", config)
    assert info["radio_id"]["other"] is None and "not checked" in info["radio_id"]["note"]


def test_flight_ms_wrap_is_unwrapped_within_a_boot():
    ms = pd.Series([2 ** 32 - 1000, 2 ** 32 - 1, 199, 1199, 50, 1050])
    boot = pd.Series([1, 1, 1, 1, 2, 2])
    out = ingest.unwrap_ms(ms, boot)
    assert out.iloc[:4].diff().dropna().gt(0).all()        # no backward jump in boot 1
    assert out.iloc[4] == 50                               # boot 2 starts its own count


def test_flight_ms_wrap_keeps_relative_time_increasing(config):
    folder = unpack(config)
    frame = pd.read_csv(folder / "telemetry.csv")
    frame["flight_ms"] = (frame["flight_ms"] + 2 ** 32 - 30000) % 2 ** 32
    frame.to_csv(folder / "telemetry.csv", index=False)
    table, _ = ingest.load_run("MC-MAIN", config)
    assert table["t_rel_s"].is_monotonic_increasing and table["t_rel_s"].max() < 200


def test_a_mid_flight_reset_runs_through_the_pipeline(config):
    folder = unpack(config)
    frame = pd.read_csv(folder / "telemetry.csv")
    later = frame["received_at"] > frame["received_at"].iloc[60]
    frame.loc[later, "boot"] = 2
    frame.loc[later, "flight_ms"] -= frame.loc[later, "flight_ms"].min()
    frame.loc[later, "sequence"] -= frame.loc[later, "sequence"].min()   # a reset restarts both
    frame.to_csv(folder / "telemetry.csv", index=False)
    results, _ = run_pipeline("MC-MAIN", config)
    assert results["info"]["source"] == "altair_mission_control"
    assert results["link"]["value"] == pytest.approx(1.0)  # a reset is not packet loss


def test_zip_without_thumbnails_folder_is_accepted(config):
    out = io.BytesIO()
    with zipfile.ZipFile(ZIP) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            if not item.filename.startswith("thumbnails/"):
                data = b"[]" if item.filename == "thumbnail_manifest.json" else source.read(item)
                target.writestr(item, data)
    folder = intake.save_run("NO-THUMBS", [("mission_zip", "x.zip", out.getvalue())], config)
    assert not (folder / "thumbnails").exists()
    results, _ = run_pipeline("NO-THUMBS", config)
    assert results["info"]["thumbnail_files"] is None
    assert results["images"]["thumbnails"].empty


def test_thumbnail_with_unknown_camera_boot_has_no_height(config):
    folder = unpack(config)
    (folder / "thumbnails" / "1_2.jpg").rename(folder / "thumbnails" / "7_2.jpg")
    results, _ = run_pipeline("MC-MAIN", config)
    thumbs = results["images"]["thumbnails"].set_index("file")
    assert np.isnan(thumbs.loc["7_2.jpg", "height_m"])
    assert thumbs.loc["7_2.jpg", "reason"].startswith("not measured")
    assert thumbs.loc["1_1.jpg", "time_source"] == "camera_counter_step"


def test_sd_camera_photos_are_timed_from_metadata_and_a_clock_photo(config):
    """SYNTHETIC SD camera files: IMG_0001.jpg ... with metadata.csv (camera clock, not UTC)."""
    folder = unpack(config)
    shots = folder / "images"
    shots.mkdir()
    picture = np.full((48, 64, 3), 120, np.uint8)
    rows = []
    for number, ms in [(1, 5000), (2, 112000), (3, 114000)]:
        cv2.imwrite(str(shots / f"IMG_{number:04d}.jpg"), picture)
        rows.append({"filename": f"IMG_{number:04d}.jpg", "boot_ms": ms, "mission_ms": ms,
                     "size_bytes": 1, "mode": "auto"})
    pd.DataFrame(rows).to_csv(shots / "metadata.csv", index=False)
    # IMG_0001 photographed a clock showing 05:10:05 UTC (the run starts 05:10:00)
    (folder / "flight_log.yaml").write_text(yaml.safe_dump(
        {"camera_sync": {"file": "IMG_0001.jpg", "utc": "2026-12-10T05:10:05Z", "uncertainty_s": 1}}), encoding="utf-8")
    results, _ = run_pipeline("MC-MAIN", config, until="images")
    index = results["images"]["index"].set_index("file")
    assert index.loc["IMG_0002.jpg", "time_source"] == "camera log + clock photo"
    assert pd.Timestamp(index.loc["IMG_0002.jpg", "time_utc"]) == pd.Timestamp("2026-12-10T05:11:52Z")
    assert index.loc["IMG_0002.jpg", "height_m"] == pytest.approx(86, abs=6)


def test_camera_log_is_recognised_by_add_run(config):
    data = b"filename,boot_ms,mission_ms,size_bytes,mode\nIMG_0001.jpg,5,5,10,auto\n"
    assert intake.guess_kind("metadata.csv", data, config) == "camera_log"
    assert intake.inspect_upload("camera_log", "metadata.csv", data, config)["ok"]
    assert str(intake.target_name("camera_log", "metadata.csv", config)) == "images/metadata.csv"


WINDOWS = pd.DataFrame([
    {"period": "before release", "quantity": "temp_c", "status": "accepted", "median": 25.0,
     "window_start_s": 0.0, "window_end_s": 20.0},
    {"period": "after landing", "quantity": "temp_c", "status": "accepted", "median": 27.0,
     "window_start_s": 100.0, "window_end_s": 120.0},
    {"period": "before release", "quantity": "rh_pct", "status": "accepted", "median": 50.0,
     "window_start_s": 0.0, "window_end_s": 20.0},
    {"period": "after landing", "quantity": "rh_pct", "status": "accepted", "median": 45.0,
     "window_start_s": 100.0, "window_end_s": 120.0}])
TABLE = pd.DataFrame({"time_utc": pd.to_datetime(["2026-12-12T08:00:00Z", "2026-12-12T08:02:00Z"]),
                      "t_rel_s": [0.0, 120.0]})


def test_two_references_give_one_row_each(config):
    log = {"references": [
        {"location": "launch", "time_utc": "2026-12-12T08:00:10Z", "temperature_c": 24.5,
         "rh_pct": 52, "accuracy_temp_c": 0.3, "accuracy_rh_pct": 2},
        {"location": "landing", "time_utc": "2026-12-12T08:01:50Z", "temperature_c": 27.4,
         "rh_pct": 44, "accuracy_temp_c": 0.3, "accuracy_rh_pct": 2}]}
    rows = environment.ground_comparisons(WINDOWS, TABLE, log, config)
    refs = rows[rows["comparison"].str.startswith("CanSat minus reference")]
    assert len(refs) == 4
    assert set(refs["comparison"]) == {"CanSat minus reference 1 (launch)", "CanSat minus reference 2 (landing)"}
    launch = refs[(refs["comparison"].str.contains("launch")) & (refs["quantity"] == "temp_c")].iloc[0]
    assert launch["difference"] == pytest.approx(0.5)
    landing = refs[(refs["comparison"].str.contains("landing")) & (refs["quantity"] == "temp_c")].iloc[0]
    assert landing["difference"] == pytest.approx(-0.4)


def test_old_single_reference_form_still_works(config):
    log = {"reference_temperature_c": 24.0, "reference_location": "launch",
           "reference_time_utc": "2026-12-12T08:00:10Z"}
    rows = environment.ground_comparisons(WINDOWS, TABLE, log, config)
    refs = rows[rows["comparison"] == "CanSat minus reference instrument"]
    assert len(refs) == 2
    assert refs.iloc[0]["difference"] == pytest.approx(1.0)


def test_bad_transect_is_refused(config):
    from altair_post.transect import read_transect
    bad = io.BytesIO(b"time_utc,lat,lon,site_type,temp_c,rh_pct,surface_ir_c,instrument,note\n"
                     b"2026-12-11T07:30:00Z,26.2,50.5,beach,24,60,,x,\n")
    with pytest.raises(ValueError, match="site_type"):
        read_transect(bad, config)


def test_readiness_blocks_without_satellite_outputs_and_names_the_level(config):
    from altair_post.readiness import readiness
    folder = config["paths"]["runs"] / "ONLY-LOG"
    folder.mkdir(parents=True)
    (folder / "flight_log.yaml").write_text("build: B\n", encoding="utf-8")
    text, ok = readiness(config, "ONLY-LOG")
    assert not ok and "BLOCK satellite outputs" in text and "BLOCK outputs/dashboard" in text
    assert "E: no usable telemetry" in text and "tower position" in text


def test_readiness_finds_level_b(config):
    from altair_post.readiness import run_level
    unpack(config)
    level, lines = run_level("MC-MAIN", config)
    assert level == "B"
    assert any("flight_log.yaml" in name and "missing" in detail for _, name, detail in lines)


def test_cli_readiness_exits_non_zero_when_blocked(config, tmp_path):
    from altair_post import cli
    path = tmp_path / "config.yaml"
    raw = yaml.safe_load((Path(__file__).parents[1] / "config.yaml").read_text(encoding="utf-8"))
    raw["paths"] = {k: str(v) for k, v in config["paths"].items()}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        cli.main(["readiness", "--config", str(path)])
    assert stop.value.code == 1


def test_pack_refuses_without_an_export(config):
    from altair_post.pack import pack
    with pytest.raises(FileNotFoundError):
        pack(config)


def test_dew_point_from_still_period_medians():
    from altair_post.environment import dew_point, dew_point_rows
    assert dew_point(25.0, 50.0) == pytest.approx(13.9, abs=0.1)
    rows = [{"period": "after landing", "quantity": "temp_c", "status": "accepted", "median": 25.0},
            {"period": "after landing", "quantity": "rh_pct", "status": "not steady", "median": np.nan}]
    found = dew_point_rows(rows)
    assert len(found) == 1 and found[0]["status"] == "not measured"


@pytest.mark.parametrize("tau, allowed", [(None, False), (3.0, True), (8.0, False)])
def test_air_profile_needs_a_fast_thermometer(config, tau, allowed):
    from altair_post.environment import air_profile_decision
    if tau is not None:
        folder = config["paths"]["tables"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "settle_test.json").write_text(f'{{"quantities": {{"temp_c": {{"tau_s": {tau}}}}}}}', encoding="utf-8")
    flight = {"detected": True, "release_t_s": 100.0, "landing_t_s": 120.0}     # 20 s descent
    found = air_profile_decision(flight, config)
    assert found["allowed"] is allowed and found["reason"]
