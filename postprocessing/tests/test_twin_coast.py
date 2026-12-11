"""Coast twin (what-if surface temperature model) on SYNTHETIC rasters only."""

import copy

import numpy as np
import pytest

from altair_post.satellite.classify import BARE, BUILT, VEGETATION
from altair_post.twin import coast


def settings_for(config, predictors=("ndvi",)):
    settings = copy.deepcopy(config["twin"]["coast"])
    settings["predictors"] = list(predictors)
    settings["bootstrap_samples"] = 20
    settings["block_m"] = 300           # 10 px blocks on a 30 m grid: 36 blocks
    settings["primary_model"] = "linear"  # these tests check the linear model's arithmetic
    settings["min_profile_px"] = 1
    return settings


def synthetic(slope=-8.0, noise=0.3, signal=True, size=60, seed=0):
    """SYNTHETIC: LST = 45 + slope * NDVI + noise on a land-only grid."""
    rng = np.random.default_rng(seed)
    ndvi = rng.uniform(0.0, 0.5, (size, size))
    lst = (45 + slope * ndvi if signal else 45 + 0 * ndvi) + rng.normal(0, noise, (size, size))
    classes = np.full((size, size), BARE, np.uint8)
    classes[ndvi > 0.4] = VEGETATION
    classes[:, :5] = BUILT
    layers = {"ndvi": ndvi, "brightness": 0.3 + 0 * ndvi}
    return layers, lst, classes


def fit_for(config, signal=True, target=None, predictors=("ndvi",)):
    layers, lst, classes = synthetic(signal=signal)
    settings = settings_for(config, predictors)
    target = np.ones(classes.shape, bool) if target is None else target
    water = np.zeros(classes.shape)
    fit = coast.calibrate(layers, lst, classes, target, water, settings, 30)
    fit["water_c"] = 30.0
    return fit, settings


def test_linear_model_recovers_slope_and_beats_baseline(config):
    fit, _ = fit_for(config)
    row = coast.coefficients(fit["model"], fit["predictors"], fit["x"])[0]
    assert row["k_per_unit"] == pytest.approx(-8.0, abs=0.3)
    linear = fit["models"]["linear"]["metrics"]
    assert linear["cv_r2"] > 0.9
    assert linear["cv_rmse_k"] < linear["baseline_rmse_k"]
    assert fit["gate_passed"]


def test_pure_noise_has_no_skill_and_scenarios_are_refused(config):
    fit, settings = fit_for(config, signal=False)
    assert fit["models"]["linear"]["metrics"]["cv_r2"] < 0.1
    assert not fit["gate_passed"]
    table = coast.run_scenarios(fit, settings, np.random.default_rng(0))
    assert table["status"].str.startswith("not run").all()


def test_scenario_change_is_slope_times_ndvi_change(config):
    fit, _ = fit_for(config)
    b = coast.coefficients(fit["model"], fit["predictors"], fit["x"])[0]["k_per_unit"]
    chosen = np.arange(10)
    medians = {"vegetation": np.array([0.45])}
    new = coast.apply_scenario(fit["x"], {"to": "vegetation"}, chosen, fit["predictors"], medians)
    effect = coast.scenario_effect(fit["model"], fit["x"], new, chosen, fit["target"])
    expected = b * (0.45 - fit["x"][chosen, 0]).mean()
    assert effect["changed_c"] == pytest.approx(expected, abs=1e-6)


def test_tiny_patch_is_refused(config):
    layers, lst, classes = synthetic()
    target = np.zeros(classes.shape, bool)
    target[0, 10:12] = True                      # two pixels only
    classes[0, 10:12] = BARE
    settings = settings_for(config)
    fit = coast.calibrate(layers, lst, classes, target, np.zeros(classes.shape), settings, 30)
    fit["water_c"] = 30.0
    settings["scenarios"] = [{"name": "tiny", "from": "bare_reclaimed", "to": "vegetation",
                              "share": 1.0, "placement": "random"}]
    table = coast.run_scenarios(fit, settings, np.random.default_rng(0))
    assert table["status"].iloc[0].startswith("refused")


def test_ok_scenario_has_interval_and_cooling(config):
    fit, settings = fit_for(config)
    settings["scenarios"] = [{"name": "green", "from": "bare_reclaimed", "to": "vegetation",
                              "share": 0.5, "placement": "random"}]
    row = coast.run_scenarios(fit, settings, np.random.default_rng(0)).iloc[0]
    assert row["status"] == "ok"
    assert row["change_on_changed_c"] < 0          # greener is cooler in this synthetic world
    assert row["ci_low_c"] <= row["change_on_changed_c"] <= row["ci_high_c"]


def test_clipping_is_flagged():
    x = np.array([[0.0, 1.0], [1.0, 2.0]])
    new = np.array([[2.0, 1.0], [1.0, 2.0]])
    out, clipped = coast.clip(new, x)
    assert clipped == 1 and out[0, 0] == 1.0


def test_distance_to_water_in_metres():
    water = np.zeros((5, 5))
    water[0] = 1
    distance = coast.distance_to_water(water, 30)
    assert distance[0, 0] == 0 and distance[4, 2] == pytest.approx(120)
