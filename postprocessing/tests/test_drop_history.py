"""The drop against history (explorer "The drop" page). All data here is SYNTHETIC."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from altair_post import drop_history


def write_power(folder, rows):
    """A tiny NASA POWER hourly export in UTC (SYNTHETIC)."""
    folder.mkdir(parents=True, exist_ok=True)
    header = ["-BEGIN HEADER-", "SYNTHETIC test file", "Dates (month/day/year): in UTC",
              "Elevation from MERRA-2: Average for 0.5 x 0.625 degree lat/lon region = 10.0 meters",
              "-END HEADER-"]
    table = pd.DataFrame(rows, columns=["YEAR", "MO", "DY", "HR", "T2M", "RH2M", "PS"])
    (folder / "power_SYNTHETIC.csv").write_text("\n".join(header) + "\n" + table.to_csv(index=False), encoding="utf-8")


def make_config(tmp_path, site_elevation=None):
    return {"paths": {"power": tmp_path / "power", "tables": tmp_path / "tables",
                      "processed": tmp_path / "processed", "runs": tmp_path / "runs"},
            "timezone": "Asia/Bahrain", "aoi": {"lon": 50.58}, "crs": "EPSG:32639",
            "environment": {"site_elevation_m": site_elevation},
            "drop_history": {"months": [12], "window_h": 1, "min_hours": 5, "min_readings": 3,
                             "site_radius_m": 45},
            "requirements": {"pdr_descent_ms": [5.0, 11.0]},
            "twin": {"descent": {"plot_margin_s": 10, "reference_speeds": [
                {"key": "x", "speed_ms": 3.83, "source": "MCR"}]}},
            "tower": {"lat": 26.0, "lon": 50.0}, "thermal_link": {"tower_confirmed": False}}


def december_hours(temperature, humidity, hour_utc=9):
    """Ten past Decembers, three days each, at one UTC hour (12:00 Bahrain)."""
    rows = []
    for year in range(2016, 2026):
        for day, extra in ((1, 0.0), (2, 1.0), (3, 2.0)):
            rows.append([year, 12, day, hour_utc, temperature + extra, humidity + extra, 101.5])
    return rows


def write_run(config, run_id, temps, phase="ground", start="2026-12-12T09:00:00Z", windows=True):
    times = pd.date_range(start, periods=len(temps), freq="1s")
    table = pd.DataFrame({"time_utc": times.strftime("%Y-%m-%dT%H:%M:%SZ"), "t_rel_s": np.arange(len(temps)),
                          "temp_c": temps, "rh_pct": 50.0, "pressure_hpa": 1015.0, "phase": phase})
    (config["paths"]["processed"] / run_id).mkdir(parents=True)
    table.to_csv(config["paths"]["processed"] / run_id / "telemetry_clean.csv", index=False)
    (config["paths"]["tables"] / run_id).mkdir(parents=True)
    if windows:
        pd.DataFrame([{"period": "first period", "quantity": "temp_c", "sensor": "BMP180",
                       "status": "accepted", "window_start_s": 0, "window_end_s": len(temps),
                       "median": float(np.median(temps))}]).to_csv(
            config["paths"]["tables"] / run_id / "environment_windows.csv", index=False)


def test_rank_is_share_of_past_hours_below():
    assert drop_history.percentile_rank([1, 2, 3, 4], 5) == 100
    assert drop_history.percentile_rank([1, 2, 3, 4], 0) == 0
    assert drop_history.percentile_rank([1, 2, 3, 4], 2.5) == 50


def test_drop_air_placed_among_past_decembers(tmp_path):
    config = make_config(tmp_path)
    write_power(config["paths"]["power"], december_hours(20.0, 60.0))
    write_run(config, "SYN", [25.0] * 10)
    result = drop_history.past_decembers(config, "SYN")
    assert result["status"] == "ok"
    assert result["hour_local"] == 12
    temp = next(q for q in result["quantities"] if q["key"] == "temp_c")
    assert temp["n"] == 30 and temp["cansat"] == 25.0 and temp["rank_pct"] == 100
    assert temp["p50"] == pytest.approx(21.0)
    # humidity had no steady window, so it falls back to the median of the ground rows
    rh = next(q for q in result["quantities"] if q["key"] == "rh_pct")
    assert rh["cansat"] == 50.0
    # pressure is never compared without the site elevation
    pressure = next(q for q in result["quantities"] if q["key"] == "pressure_hpa")
    assert pressure["status"] == "not measured" and "site_elevation_m" in pressure["reason"]


def test_pressure_compared_when_site_elevation_is_set(tmp_path):
    config = make_config(tmp_path, site_elevation=5.0)
    write_power(config["paths"]["power"], december_hours(20.0, 60.0))
    write_run(config, "SYN", [25.0] * 10)
    pressure = next(q for q in drop_history.past_decembers(config, "SYN")["quantities"]
                    if q["key"] == "pressure_hpa")
    assert pressure["status"] == "ok" and 1000 < pressure["p50"] < 1030


def test_short_ground_period_uses_plain_median(tmp_path):
    config = make_config(tmp_path)
    write_run(config, "SYN", [24.0, 25.0, 26.0, 27.0], windows=False)
    values, notes, when = drop_history.ground_air(config, "SYN")
    assert values["temp_c"] == 25.5
    assert "steadiness not checked" in notes["temp_c"]
    assert when is not None


def test_too_few_ground_readings_is_not_measured(tmp_path):
    config = make_config(tmp_path)
    write_run(config, "SYN", [24.0, 25.0], windows=False)
    values, notes, _ = drop_history.ground_air(config, "SYN")
    assert values["temp_c"] is None and notes["temp_c"].startswith("not measured")


def test_no_power_files_is_not_measured(tmp_path):
    config = make_config(tmp_path)
    write_run(config, "SYN", [25.0] * 10)
    result = drop_history.past_decembers(config, "SYN")
    assert result["status"] == "not measured" and "POWER" in result["reason"]


def test_ground_history_years_and_first_land_year(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    # a 4 x 4 grid of 30 m pixels; the site circle covers the middle 2 x 2
    grid = SimpleNamespace(width=4, height=4, resolution=30, bounds=(0, 0, 120, 120))
    monkeypatch.setattr(drop_history, "make_grid", lambda *_: grid)
    monkeypatch.setattr("rasterio.warp.transform", lambda *_: ([60.0], [60.0]))
    sea, land = np.ones((4, 4), np.uint8), np.full((4, 4), 2, np.uint8)
    maps = {"years": [1990, 2000, 2010], "year_scenes": [3, 3, 3],
            "year_classes": np.stack([sea, sea, land]),
            "lst_aug_oct_before": np.full((4, 4), 30.0), "lst_aug_oct_after": np.full((4, 4), 40.0)}
    result = drop_history.ground_history(config, "SYN", maps)
    assert result["status"] == "ok"
    assert result["was_sea_first_year"] is True and result["first_mostly_land_year"] == 2010
    assert result["years"][2]["shares"]["built_up"] == 1.0
    assert result["heat_c"]["aug_oct_after"] == 40.0
    assert result["site"]["confirmed"] is False


def test_ground_history_weighted_by_modelled_landings(tmp_path, monkeypatch):
    """No GPS: the land-cover shares are weighted by where modelled landings fell."""
    config = make_config(tmp_path)
    grid = SimpleNamespace(width=4, height=4, resolution=30, bounds=(0, 0, 120, 120))
    monkeypatch.setattr(drop_history, "make_grid", lambda *_: grid)
    monkeypatch.setattr("rasterio.warp.transform", lambda *_: ([60.0], [60.0]))
    folder = config["paths"]["tables"] / "SYN"
    folder.mkdir(parents=True)
    # three landings in the north-east pixel (built-up), one in the south-west (water)
    pd.DataFrame({"option": "a", "height_m": 100.0, "east_m": [20, 20, 20, -20], "north_m": [20, 20, 20, -20]}
                 ).to_csv(folder / "twin_landing_points.csv", index=False)
    classes = np.ones((4, 4), np.uint8)
    classes[1, 2] = 2   # row 1 (y 60-90), column 2 (x 60-90): north-east of the tower
    maps = {"years": [2020], "year_scenes": [3], "year_classes": classes[None]}
    result = drop_history.ground_history(config, "SYN", maps)
    assert result["years"][0]["shares"]["built_up"] == pytest.approx(0.75)
    assert result["years"][0]["shares"]["water"] == pytest.approx(0.25)
    assert "no GPS" in result["area"] and "highest modelled" in result["area"]


def test_descent_references_keep_every_document():
    refs = drop_history.descent_references(make_config_like())
    assert refs[0] == {"label": "PDR requirement", "low": 5.0, "high": 11.0}
    assert refs[1]["low"] == refs[1]["high"] == 3.83


def make_config_like():
    return {"requirements": {"pdr_descent_ms": [5.0, 11.0]},
            "twin": {"descent": {"reference_speeds": [{"key": "x", "speed_ms": 3.83, "source": "MCR"}]}}}


def test_pressure_not_compared_without_grid_height(tmp_path):
    config = make_config(tmp_path, site_elevation=5.0)
    folder = config["paths"]["power"]
    write_power(folder, december_hours(20.0, 60.0))
    path = folder / "power_SYNTHETIC.csv"
    path.write_text("\n".join(l for l in path.read_text(encoding="utf-8").splitlines() if "region" not in l), encoding="utf-8")
    write_run(config, "SYN", [25.0] * 10)
    pressure = next(q for q in drop_history.past_decembers(config, "SYN")["quantities"]
                    if q["key"] == "pressure_hpa")
    assert pressure["status"] == "not measured" and "grid-cell height" in pressure["reason"]
