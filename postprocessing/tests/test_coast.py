"""Coast and tide checks. All arrays here are SYNTHETIC."""

import numpy as np
import pandas as pd
import pytest

from altair_post.satellite import coast
from altair_post.satellite.classify import BARE, BUILT, VEGETATION, WATER


def test_band_includes_both_ends_and_ignores_nan():
    occ = np.array([0.1, 0.2, 0.5, 0.8, 0.9, np.nan])
    assert coast.in_band(occ, [0.2, 0.8]).tolist() == [False, True, True, True, False, False]


def test_sometimes_water_area_and_share_of_change_inside_it():
    occ_before = np.array([[1.0, 0.5, 0.5, 0.0]])
    occ_after = np.array([[0.0, 0.0, 0.3, 0.0]])
    before = np.array([[WATER, WATER, WATER, VEGETATION]])
    after = np.array([[BUILT, BARE, WATER, VEGETATION]])
    rows, either = coast.sometimes_water_rows({"before": occ_before, "after": occ_after},
                                              before, after, [0.2, 0.8], 30)
    values = {r["quantity"]: r["value"] for r in rows}
    ha = 0.09
    assert values["sometimes-water area, before epoch (ha)"] == pytest.approx(2 * ha)
    assert values["sometimes-water area, after epoch (ha)"] == pytest.approx(1 * ha)
    assert values["water to built-up or bare change (ha)"] == pytest.approx(2 * ha)
    assert values["of which inside sometimes-water in either epoch (ha)"] == pytest.approx(1 * ha)
    assert values["of which inside sometimes-water in either epoch (%)"] == pytest.approx(50.0)
    assert either.tolist() == [[False, True, True, False]]


def test_no_change_gives_nan_share_not_zero():
    rows, _ = coast.sometimes_water_rows({"before": np.zeros((1, 2)), "after": np.zeros((1, 2))},
                                         np.full((1, 2), VEGETATION), np.full((1, 2), VEGETATION),
                                         [0.2, 0.8], 30)
    share = [r for r in rows if r["quantity"].endswith("either epoch (%)")][0]["value"]
    assert np.isnan(share)


class FakeStack:
    def __init__(self):
        a = np.array([[1, 1, 0, 0]], float)
        b = np.array([[1, 0, 0, 0]], float)
        c = np.array([[np.nan, np.nan, np.nan, 1]], float)    # mostly masked
        self.water = np.stack([a, b, c])
        self.dates = ["2020-08-01", "2020-09-01", "2021-08-01"]
        self.ids = ["a", "b", "c"]


def test_scene_water_fraction_and_yearly_spread():
    scenes = coast.scene_water_table(FakeStack(), 0.8)
    assert scenes["water_pct"].round(1).tolist() == [50.0, 25.0, 100.0]
    assert scenes["used_in_spread"].tolist() == [True, True, False]
    spread = coast.yearly_spread(scenes)
    assert spread["year"].tolist() == [2020]
    row = spread.iloc[0]
    assert (row.water_pct_min, row.water_pct_median, row.water_pct_max) == (25.0, 37.5, 50.0)


def test_no_tide_folder_is_not_measured(tmp_path):
    table, files = coast.read_tide(tmp_path / "missing")
    assert table is None and files == []


def test_tide_table_is_attached_only_within_the_gap(tmp_path):
    (tmp_path / "t.csv").write_text("time_utc,height_m,station\n"
                                    "2020-08-01T06:30:00Z,1.2,SYNTHETIC\n"
                                    "2020-09-01T12:00:00Z,0.4,SYNTHETIC\n", encoding="utf-8")
    tide, files = coast.read_tide(tmp_path)
    scenes = pd.DataFrame({"date": ["2020-08-01", "2020-09-01"], "time_utc": ["06:40:00", "06:40:00"]})
    out = coast.attach_tide(scenes, tide, 30)
    assert out["tide_height_m"].iloc[0] == 1.2
    assert np.isnan(out["tide_height_m"].iloc[1])           # nearest reading is hours away


def test_tide_table_with_wrong_columns_is_rejected(tmp_path):
    (tmp_path / "t.csv").write_text("when,level\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        coast.read_tide(tmp_path)
