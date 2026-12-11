"""CanSat against satellite on SYNTHETIC patches whose fractions are known."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from rasterio.transform import from_origin

from altair_post import contracts as C
from altair_post.comparison import (agreement_matrix, inside_pixels, overall_agreement,
                                    pixel_table, purity_summary, run_comparison, sensitivity)
from altair_post.outputs import Recorder
from altair_post.scales import fractions

IDS = C.CLASS_IDS
GRID = SimpleNamespace(left=0.0, top=100.0, resolution=10.0, width=10, height=10)
TRANSFORM = from_origin(0.0, 100.0, 10.0, 10.0)


def level(water_left=5, cover_rows=slice(2, 6), cover_cols=slice(2, 8)):
    """Left pixels: 80% water, 20% shade. Right pixels: 50% built-up, 30% bare, 20% vegetation."""
    stack = np.zeros((len(IDS), 10, 10), np.float32)
    stack[IDS["water"] - 1, :, :water_left] = 0.8
    stack[IDS["shade"] - 1, :, :water_left] = 0.2
    stack[IDS["built_up"] - 1, :, water_left:] = 0.5
    stack[IDS["bare_reclaimed"] - 1, :, water_left:] = 0.3
    stack[IDS["vegetation"] - 1, :, water_left:] = 0.2
    covered = np.zeros((10, 10), bool)
    covered[cover_rows, cover_cols] = True
    return stack, covered, TRANSFORM


def satellite(water_left=5):
    classes = np.full((10, 10), IDS["built_up"], np.uint8)
    classes[:, :water_left] = IDS["water"]
    return classes


def test_fractions_are_recovered_within_two_percent():
    ground = np.full((1000, 1000), IDS["built_up"], np.uint8)       # 100 m square at 0.1 m
    ground[:, :550] = IDS["water"]                                   # the edge cuts a pixel in half
    stack, coverage, _ = fractions(ground, from_origin(0, 100, 0.1, 0.1), "EPSG:32639", 10,
                                   (0, 0, 100, 100))
    assert coverage.min() == pytest.approx(1.0, abs=0.02)
    assert stack[IDS["water"] - 1, 0, 5] == pytest.approx(0.5, abs=0.02)
    assert stack[IDS["water"] - 1, 0, 4] == pytest.approx(1.0, abs=0.02)
    assert stack[IDS["built_up"] - 1, 0, 6] == pytest.approx(1.0, abs=0.02)


def test_inside_pixels_gives_the_mean_fractions_per_satellite_class():
    pixels = pixel_table(level(), satellite(), GRID)
    inside = inside_pixels(pixels).set_index("satellite_class")
    assert inside.loc["water", "mean_fraction_water"] == pytest.approx(0.8, abs=0.02)
    assert inside.loc["water", "mean_fraction_shade"] == pytest.approx(0.2, abs=0.02)
    assert inside.loc["built_up", "mean_fraction_built_up"] == pytest.approx(0.5, abs=0.02)
    assert inside.loc["built_up", "mean_fraction_bare_reclaimed"] == pytest.approx(0.3, abs=0.02)
    assert inside.loc["vegetation", "pixels"] == 0 and np.isnan(inside.loc["vegetation", "mean_fraction_water"])
    assert inside.loc["water", "pixels"] + inside.loc["built_up", "pixels"] == len(pixels)


def test_agreement_matrix_counts_and_row_percentages():
    pixels = pixel_table(level(), satellite(), GRID)
    matrix = agreement_matrix(pixels).set_index("satellite_class")
    assert matrix.loc["water", "count_water"] == matrix.loc["water", "pixels"]
    assert matrix.loc["water", "pct_water"] == pytest.approx(100.0)
    assert matrix.loc["built_up", "count_built_up"] == matrix.loc["built_up", "pixels"]


def test_overall_agreement_is_given_with_and_without_shade_and_other():
    stack, covered, transform = level()
    stack[:, :, :5] = 0.0                                           # left pixels become mostly shade
    stack[IDS["shade"] - 1, :, :5] = 0.7
    stack[IDS["water"] - 1, :, :5] = 0.3
    everything, mappable, count = overall_agreement(pixel_table((stack, covered, transform), satellite(), GRID))
    assert everything == pytest.approx(0.5) and mappable == pytest.approx(1.0) and count == 12


def test_purity_summary_uses_the_configured_thresholds(config):
    pixels = pixel_table(level(), satellite(), GRID)
    purity = purity_summary(pixels, config["scales"]).set_index("satellite_class")
    assert purity.loc["water", "share_pure"] == 0.0 and purity.loc["built_up", "share_mixed"] == 0.0
    assert purity.loc["built_up", "share_pure"] == 0.0              # the largest share is 0.5, not 0.9


def test_sensitivity_range_contains_the_unshifted_agreement():
    one = (level(water_left=5), satellite(water_left=5))
    base = overall_agreement(pixel_table(one[0], one[1], GRID))[0]
    found = sensitivity(one[0], one[1], GRID, distance_m=5.0)
    assert found["all"][0] <= base <= found["all"][1]
    assert found["all"][0] < found["all"][1]                       # a 5 m shift moves the boundary pixels


def run(config, patches, maps, times=("2026-12-10T08:00:05Z",)):
    recorder = Recorder(config, [], {})
    index = pd.DataFrame({"time_utc": list(times)})
    return run_comparison(patches, maps, {s: GRID for s in maps}, {"run_id": "SYNTHETIC"}, index,
                          config, recorder), recorder


def patch(**options):
    return {"levels": {10: level(**options)}, "rmse_m": 1.0}


def test_too_few_pixels_says_so_and_writes_no_tables(config, tmp_path):
    config["scales"]["min_pixels"] = 100
    maps = {"sentinel2": (satellite(), GRID, tmp_path / "classes.npz")}
    summary, recorder = run(config, [patch()], maps)
    entry = summary["sources"]["sentinel2"]
    assert entry["status"] == "too few satellite pixels to compare" and "min_pixels" in entry["reason"]
    assert not any(p.name.startswith("agreement") for p in recorder.written)


def test_no_landsat_map_is_not_measured_not_an_error(config, tmp_path):
    maps = {"sentinel2": (satellite(), GRID, tmp_path / "classes.npz")}
    summary, _ = run(config, [patch()], maps)
    assert summary["sources"]["landsat"]["status"] == "not measured"
    assert "landsat" in summary["sources"]["landsat"]["reason"]


def test_date_gap_between_the_scenes_and_the_drop(config, tmp_path):
    config["scales"]["min_pixels"] = 1
    path = tmp_path / "classes.npz"
    np.savez_compressed(path, classes=satellite(), scene_dates=np.array(["2026-10-21", "2026-10-01"]))
    summary, _ = run(config, [patch()], {"sentinel2": (satellite(), GRID, path)})
    entry = summary["sources"]["sentinel2"]
    assert entry["scene_dates"] == ["2026-10-01", "2026-10-21"] and entry["scenes"] == 2
    assert entry["gap_days"] == [50, 70] and summary["drop_date"] == "2026-12-10"


def test_full_run_writes_the_tables_for_each_source(config, tmp_path):
    config["scales"]["min_pixels"] = 1
    maps = {"sentinel2": (satellite(), GRID, tmp_path / "s2.npz")}
    summary, recorder = run(config, [patch()], maps)
    entry = summary["sources"]["sentinel2"]
    assert entry["status"] == "measured" and entry["agreement_all"] is not None
    assert entry["misregistration_m"] == pytest.approx(5.0)         # half a satellite pixel at least
    assert entry["agreement_range_all"][0] <= entry["agreement_all"] <= entry["agreement_range_all"][1]
    names = {p.name for p in recorder.written}
    assert {"agreement_sentinel2.csv", "inside_pixels_sentinel2.csv", "purity_summary_sentinel2.csv",
            "inside_pixels_sentinel2.png", "comparison.json"} <= names


def test_landsat_is_compared_at_30_m(config, tmp_path):
    config["scales"]["min_pixels"] = 1
    grid30 = SimpleNamespace(left=0.0, top=300.0, resolution=30.0, width=10, height=10)
    stack = np.zeros((len(IDS), 10, 10), np.float32)
    stack[IDS["built_up"] - 1] = 0.6
    stack[IDS["water"] - 1] = 0.4
    covered = np.zeros((10, 10), bool)
    covered[1:5, 1:5] = True
    landsat = np.full((10, 10), IDS["built_up"], np.uint8)
    recorder = Recorder(config, [], {})
    index = pd.DataFrame({"time_utc": [""]})
    summary = run_comparison([{"levels": {30: (stack, covered, from_origin(0, 300, 30, 30))}, "rmse_m": 0.5}],
                             {"landsat": (landsat, grid30, tmp_path / "l.npz")}, {"landsat": grid30},
                             {"run_id": "SYNTHETIC"}, index, config, recorder)
    entry = summary["sources"]["landsat"]
    assert entry["resolution_m"] == 30 and entry["pixels"] == 16 and entry["agreement_all"] == 1.0
    assert entry["misregistration_m"] == pytest.approx(15.0)       # half a Landsat pixel
    assert summary["drop_date"] is None and entry["gap_days"] is None
    assert "sentinel2" in summary["sources"] and summary["sources"]["sentinel2"]["status"] == "not measured"


def test_through_the_pipeline_on_the_synthetic_drop(config):
    from altair_post.pipeline import run_pipeline
    from altair_post.satellite.grid import make_grid
    from test_pipeline import drop_with_images
    run_id, _, _ = drop_with_images(config)
    grid = make_grid(config, "sentinel2")
    config["paths"]["maps"].mkdir(parents=True, exist_ok=True)
    np.savez_compressed(config["paths"]["maps"] / "classes_recent_sentinel2.npz",
                        classes=np.full((grid.height, grid.width), IDS["built_up"], np.uint8))
    config["scales"]["min_pixels"] = 1
    results, files = run_pipeline(run_id, config)
    names = {p.name for p in files}
    assert {"comparison.json", "inside_pixels_sentinel2.csv", "agreement_sentinel2.csv"} <= names
    entry = results["scales"]["comparison"]["sources"]["sentinel2"]
    assert entry["status"] == "measured" and entry["pixels"] >= 1
    inside = pd.read_csv(next(p for p in files if p.name == "inside_pixels_sentinel2.csv")).set_index("satellite_class")
    fractions_sum = inside.loc["built_up", [c for c in inside.columns if c.startswith("mean_fraction")]].sum()
    assert fractions_sum == pytest.approx(1.0, abs=0.02)


def test_a_map_without_stored_dates_says_so(config, tmp_path):
    config["scales"]["min_pixels"] = 1
    path = tmp_path / "old.npz"
    np.savez_compressed(path, classes=satellite())                  # made before dates were stored
    summary, _ = run(config, [patch()], {"sentinel2": (satellite(), GRID, path)})
    entry = summary["sources"]["sentinel2"]
    assert entry["scene_dates"] is None and "rerun the change stage" in entry["scene_dates_note"]
    assert entry["gap_days"] is None


def test_exported_comparison_columns_match_what_the_stage_writes(config):
    """The dashboard contract must not drift from comparison.py (SYNTHETIC pixels)."""
    import pandas as pd
    from altair_post import contracts
    from altair_post.comparison import agreement_matrix, inside_pixels, purity_summary

    rows = []
    for satellite in contracts.SATELLITE_CLASSES:
        for _ in range(3):
            rows.append({"x": 0, "y": 0, "purity": 0.7, "cansat_class": satellite,
                         "satellite_class": satellite,
                         **{f"fraction_{n}": 1.0 / len(contracts.CLASS_IDS) for n in contracts.CLASS_IDS}})
    pixels = pd.DataFrame(rows)
    for source in contracts.COMPARISON_SOURCES:
        assert list(agreement_matrix(pixels).columns) == contracts.CSV_COLUMNS[f"comparison/agreement_{source}.csv"]
        assert list(inside_pixels(pixels).columns) == contracts.CSV_COLUMNS[f"comparison/inside_pixels_{source}.csv"]
        assert list(purity_summary(pixels, config["scales"]).columns) == \
            contracts.CSV_COLUMNS[f"comparison/purity_summary_{source}.csv"]
