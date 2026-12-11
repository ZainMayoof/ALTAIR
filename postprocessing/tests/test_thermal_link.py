"""CanSat drop beside satellite surface temperature, on SYNTHETIC maps and tables."""

import numpy as np
import pandas as pd
import pytest
from rasterio.transform import from_origin
from rasterio.warp import transform as warp_points

from altair_post import thermal_link
from altair_post.contracts import CLASS_IDS

LEFT, TOP, RES, SIZE = 456000.0, 2904000.0, 30.0, 40   # 1.2 x 1.2 km, inside UTM 39N


def write_map(config, name, lst, relative=None):
    """SYNTHETIC thermal-stage map in the same format as satellite/thermal.py writes."""
    path = config["paths"]["maps"] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    relative = lst - 30.0 if relative is None else relative
    np.savez_compressed(path, lst_c=lst.astype(np.float32), relative_c=relative.astype(np.float32),
                        classes=np.full(lst.shape, 2, np.uint8),
                        bounds_utm=np.array([LEFT, TOP - SIZE * RES, LEFT + SIZE * RES, TOP]),
                        crs=np.array("EPSG:32639"), resolution_m=np.array(30))
    return path


def synthetic_maps(config):
    """LST rises by 1 °C per column: column c holds 40 + c (Aug to Oct), 20 + c (December)."""
    columns = np.tile(np.arange(SIZE, dtype=float), (SIZE, 1))
    write_map(config, config["thermal_link"]["seasons"]["aug_oct"], 40 + columns)
    write_map(config, config["thermal_link"]["seasons"]["december"], 20 + columns)


def lonlat(x, y):
    lon, lat = warp_points("EPSG:32639", "EPSG:4326", [x], [y])
    return lat[0], lon[0]


def run_table(lat=None, lon=None, landed=True):
    """SYNTHETIC clean telemetry: 10 rows, the last 5 landed at 31 °C air."""
    times = pd.date_range("2026-12-12T08:00:00Z", periods=10, freq="1s")
    return pd.DataFrame({"time_utc": times, "t_rel_s": np.arange(10.0),
                         "temp_c": [30.0] * 5 + [31.0] * 5,
                         "phase": ["descent"] * 5 + ["landed" if landed else "descent"] * 5,
                         "lat": [lat] * 10, "lon": [lon] * 10})


INFO = {"run_id": "SYNTHETIC-LINK", "inputs": []}
FLIGHT = {"detected": True, "landing_utc": "2026-12-12T08:00:05.000Z"}


def test_footprint_classes_get_their_lst_and_pixel_counts(config):
    synthetic_maps(config)
    # SYNTHETIC footprint: 1 m cells over the 60 m x 30 m covering two LST columns (10 and 11).
    # Left half water, right half built-up.
    width, height = 60, 30
    transform = from_origin(LEFT + 10 * RES, TOP - 5 * RES, 1.0, 1.0)
    stack = np.zeros((len(CLASS_IDS), height, width), np.float32)
    stack[CLASS_IDS["water"] - 1, :, :30] = 1
    stack[CLASS_IDS["built_up"] - 1, :, 30:] = 1
    covered = np.ones((height, width), bool)
    patch = {"file": "IMG_1.jpg", "levels": {1.0: (stack, covered, transform)},
             "classes": np.zeros((height, width), np.uint8),
             "bounds": (LEFT + 300, TOP - 180, LEFT + 360, TOP - 150)}
    result, files = thermal_link.run_thermal_link(run_table(), INFO, FLIGHT,
                                                  {"patches": [patch]}, config)
    table = result["table"].set_index("class")
    assert table.loc["CanSat: water", "lst_aug_oct_c"] == pytest.approx(50.0)
    assert table.loc["CanSat: built_up", "lst_aug_oct_c"] == pytest.approx(51.0)
    assert table.loc["CanSat: built_up", "lst_december_c"] == pytest.approx(31.0)
    assert table.loc["CanSat: water", "relative_heat_c"] == pytest.approx(20.0)
    # one 30 m LST pixel each is far below one 100 m thermal measurement: counted as 1
    assert (table["thermal_pixels"] == 1).all()
    assert "1 LST pixels" in table.loc["CanSat: water", "note"]
    assert any(str(p).endswith("thermal_link.png") for p in files)


def test_gps_landing_point_is_used(config):
    synthetic_maps(config)
    x, y = LEFT + 20.5 * RES, TOP - 20.5 * RES           # centre of column 20
    lat, lon = lonlat(x, y)
    result, _ = thermal_link.run_thermal_link(run_table(lat, lon), INFO, FLIGHT, None, config)
    row = result["table"].iloc[0]
    assert row["source_of_position"] == "GPS after landing"
    # pixels within 100 m of the centre of column 20 are symmetric around it: median 40 + 20
    assert row["lst_aug_oct_c"] == pytest.approx(60.0)
    assert row["thermal_pixels"] >= 2
    assert row["cansat_air_c"] == pytest.approx(31.0)     # landed-phase median, context only


def test_unconfirmed_tower_is_not_used_and_confirmed_one_is(config):
    synthetic_maps(config)
    lat, lon = lonlat(LEFT + 5.5 * RES, TOP - 5.5 * RES)
    config["tower"] = {"lat": lat, "lon": lon}
    config["thermal_link"]["tower_confirmed"] = False
    result, _ = thermal_link.run_thermal_link(run_table(), INFO, FLIGHT, None, config)
    assert result["table"].iloc[0]["note"].startswith("not measured")
    assert "not yet confirmed" in result["table"].iloc[0]["note"]
    config["thermal_link"]["tower_confirmed"] = True
    result, _ = thermal_link.run_thermal_link(run_table(), INFO, FLIGHT, None, config)
    assert result["table"].iloc[0]["source_of_position"].startswith("tower")
    assert np.isfinite(result["table"].iloc[0]["lst_aug_oct_c"])


def test_no_position_is_not_measured(config):
    synthetic_maps(config)
    config["tower"] = {"lat": None, "lon": None}
    result, files = thermal_link.run_thermal_link(run_table(), INFO, FLIGHT, None, config)
    row = result["table"].iloc[0]
    assert row["note"].startswith("not measured: no georeferenced photo")
    assert np.isnan(row["lst_aug_oct_c"])
    assert not any(str(p).endswith(".png") for p in files)


def test_missing_thermal_maps_is_not_measured(config):
    x, y = LEFT + 20.5 * RES, TOP - 20.5 * RES
    lat, lon = lonlat(x, y)
    result, _ = thermal_link.run_thermal_link(run_table(lat, lon), INFO, FLIGHT, None, config)
    assert "no thermal maps" in result["table"].iloc[0]["note"]


def test_point_outside_study_area_is_not_measured(config):
    synthetic_maps(config)
    lat, lon = lonlat(LEFT - 5000, TOP + 5000)
    result, _ = thermal_link.run_thermal_link(run_table(lat, lon), INFO, FLIGHT, None, config)
    assert "outside the satellite study area" in result["table"].iloc[0]["note"]


def test_cansat_air_is_context_and_text_says_so(config):
    synthetic_maps(config)
    lat, lon = lonlat(LEFT + 20.5 * RES, TOP - 20.5 * RES)
    thermal_link.run_thermal_link(run_table(lat, lon), INFO, {"detected": False}, None, config)
    text = (config["paths"]["tables"] / INFO["run_id"] / "thermal_link.md").read_text(encoding="utf-8")
    assert "neither checks the other" in text
    table = pd.read_csv(config["paths"]["tables"] / INFO["run_id"] / "thermal_link.csv")
    assert np.isnan(table.iloc[0]["cansat_air_c"])          # no landing: no ground air value
    assert table.iloc[0]["source_of_position"].startswith("last GPS fix")
