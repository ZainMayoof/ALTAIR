"""Control coast scan verdicts on SYNTHETIC water maps."""

import numpy as np
import pytest

from altair_post.satellite.control_scan import judge

SETTINGS = {"min_observed": 0.9, "coast_water_share": [0.15, 0.85],
            "clean_max_flip": 0.01, "acceptable_max_flip": 0.02}


def coast(first_land_row, size=100):
    """SYNTHETIC: sea in the top rows, land below."""
    water = np.zeros((size, size))
    water[:first_land_row] = 1
    return water


def test_unchanged_coast_is_clean():
    assert judge(coast(40), coast(40), SETTINGS)["verdict"] == "clean"


def test_reclaimed_coast_is_changed_and_measured():
    found = judge(coast(40), coast(30), SETTINGS)    # 10 rows of sea became land
    assert found["verdict"] == "changed"
    assert found["water_to_land_pct"] == pytest.approx(10)
    assert found["water_to_land_ha"] == pytest.approx(1000 * 0.09)


def test_small_change_is_acceptable_and_erosion_counts_too():
    before, after = coast(40), coast(40)
    after[60, :] = 1                                 # 1% of land became water
    after[61, :50] = 1                               # plus 0.5%
    assert judge(before, after, SETTINGS)["verdict"] == "acceptable"


def test_open_sea_or_inland_is_not_a_coast():
    assert judge(np.ones((50, 50)), np.ones((50, 50)), SETTINGS)["verdict"] == "not a coast"
    assert judge(np.zeros((50, 50)), np.zeros((50, 50)), SETTINGS)["verdict"] == "not a coast"


def test_unobserved_window_is_not_judged():
    after = coast(40)
    after[:20] = np.nan
    assert judge(coast(40), after, SETTINGS)["verdict"] == "not judged: too little observed"
