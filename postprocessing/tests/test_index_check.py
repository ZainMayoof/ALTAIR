"""Index identities, the guards on NDWI and VARI, and that features() did not change."""

import numpy as np
import pytest

from altair_post.satellite import classify
from altair_post.satellite.classify import FEATURE_INDICES, features, indices, safe_ratio, water_mask
from altair_post.satellite.index_check import (compare_masks, disagreement_by_cover, occurrence_map)


def random_bands(seed=0, shape=(40, 40)):
    """SYNTHETIC reflectance between 0.02 and 0.6."""
    rng = np.random.default_rng(seed)
    return {name: rng.uniform(0.02, 0.6, shape) for name in
            ["blue", "green", "red", "nir", "swir1", "swir2"]}


def test_moisture_index_is_minus_ndbi():
    b = random_bands()
    moisture = (b["nir"] - b["swir1"]) / (b["nir"] + b["swir1"])
    assert np.allclose(moisture, -indices(b)["ndbi"])


def test_sentinel2_ndsi_is_mndwi():
    b = random_bands(1)
    ndsi = (b["green"] - b["swir1"]) / (b["green"] + b["swir1"])
    assert np.allclose(ndsi, indices(b)["mndwi"])


def test_ndwi_is_green_against_nir():
    b = random_bands(2)
    assert np.allclose(indices(b)["ndwi"], (b["green"] - b["nir"]) / (b["green"] + b["nir"]))


def test_vari_matches_its_formula_and_guards_a_zero_denominator():
    b = random_bands(3)
    b["green"][0, 0], b["red"][0, 0], b["blue"][0, 0] = 0.2, 0.1, 0.3    # denominator exactly 0
    b["green"][0, 1], b["red"][0, 1], b["blue"][0, 1] = 0.2, 0.1, 0.2995 # denominator 0.0005
    found = indices(b)["vari"]
    assert np.isnan(found[0, 0]) and np.isnan(found[0, 1])
    rest = (slice(1, None), slice(None))
    expected = (b["green"] - b["red"]) / (b["green"] + b["red"] - b["blue"])
    ok = np.abs(b["green"] + b["red"] - b["blue"]) >= 0.01
    assert np.allclose(found[ok], expected[ok])
    assert rest and np.isfinite(found[ok]).all()


def test_features_still_use_exactly_the_three_original_indices():
    assert FEATURE_INDICES == ("mndwi", "ndvi", "ndbi")
    b = random_bands(4, (5, 6))
    composite = np.stack([b[n] for n in classify.REFLECTIVE])
    out = features(composite)
    assert out.shape == (30, 9)                                     # 6 bands + 3 indices
    # the original three, written out from their formulas rather than taken from indices()
    expected = [safe_ratio(b["green"], b["swir1"]), safe_ratio(b["nir"], b["red"]),
                safe_ratio(b["swir1"], b["nir"])]
    for column, layer in zip(range(6, 9), expected):
        assert np.array_equal(out[:, column], layer.ravel())
    assert np.array_equal(out[:, :6], composite.reshape(6, -1).T)


def test_water_mask_is_unchanged_by_the_refactor():
    b = random_bands(5)
    valid = np.ones((40, 40), bool)
    settings = {"otsu_limits": [-0.3, 0.5]}
    mask, threshold = water_mask(b["green"], b["swir1"], valid, settings)
    values = safe_ratio(b["green"], b["swir1"])
    assert np.array_equal(mask, values > threshold) and -0.3 <= threshold <= 0.5


def test_disagreement_areas_and_cover_classes():
    ndwi = np.array([[1, 1, 0, np.nan]])
    mndwi = np.array([[1, 0, 1, 1]])
    codes = np.array([[80, 80, 50, 50]])
    rows = dict(compare_masks(ndwi, mndwi, codes, 0.01))
    assert rows["water by NDWI only"] == pytest.approx(0.01) and rows["water by MNDWI only"] == pytest.approx(0.01)
    assert rows["disagreement on WorldCover built-up"] == pytest.approx(0.01)
    table = disagreement_by_cover(ndwi, mndwi, codes, 0.01)
    assert set(table["WorldCover class"]) == {"water", "built-up"}


def test_occurrence_needs_the_share_of_scenes():
    masks = np.array([[[1.0, 0.0]], [[1.0, 0.0]], [[0.0, np.nan]]])
    assert occurrence_map(masks, 0.5)[0, 0] == 1.0 and occurrence_map(masks, 0.5)[0, 1] == 0.0
