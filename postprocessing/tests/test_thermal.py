"""Satellite surface temperature stage on SYNTHETIC stacks only."""

import json

import numpy as np
import pytest

from altair_post.satellite import fetch, thermal
from altair_post.satellite.classify import BARE, BUILT, WATER
from altair_post.satellite.stacks import Stack

KELVIN = 273.15


def synthetic_stack(class_map, celsius_by_class, scenes=6, seed=0, shift=0.0):
    """SYNTHETIC: every class at a fixed temperature plus scene-wide weather noise."""
    rng = np.random.default_rng(seed)
    shape = class_map.shape
    temperature = np.zeros((scenes, *shape), np.float32)
    water = np.zeros((scenes, *shape), np.float32)
    for i in range(scenes):
        weather = rng.normal(0, 1.0)
        for value, celsius in celsius_by_class.items():
            temperature[i][class_map == value] = celsius + weather + shift + KELVIN
        water[i] = class_map == WATER
    bands = np.zeros((scenes, 6, *shape), np.float32)
    return Stack(bands, water, temperature, [f"2000-08-{i + 1:02d}" for i in range(scenes)],
                 [f"LT05_SYNTH_{i}" for i in range(scenes)])


def coast_map(size=60):
    """Sea in the top half, built land below, bare land in a strip."""
    classes = np.full((size, size), BUILT, np.uint8)
    classes[: size // 2] = WATER
    classes[size // 2:, 40:] = BARE
    return classes


def settings(config):
    found = dict(config["thermal"])
    found["bootstrap_samples"] = 50
    return found


def test_relative_heat_removes_scene_weather(config):
    classes = coast_map()
    stack = synthetic_stack(classes, {WATER: 30.0, BUILT: 45.0, BARE: 50.0})
    table, scenes = thermal.class_summary("study", "aug_oct", "after", stack, classes,
                                          settings(config), np.random.default_rng(0))
    built = table.set_index("class").loc["built_up"]
    assert built["relative_heat_c"] == pytest.approx(15.0, abs=1e-4)
    rows = scenes[scenes["place"] == "built_up"]
    assert rows["relative_heat_c"].std() < 1e-4        # weather cancels in every scene
    assert built["ci_low_c"] <= built["lst_median_c"] <= built["ci_high_c"]


def test_summary_schema_is_exact(config):
    classes = coast_map()
    stack = synthetic_stack(classes, {WATER: 30.0, BUILT: 45.0, BARE: 50.0})
    table, _ = thermal.class_summary("study", "aug_oct", "after", stack, classes,
                                     settings(config), np.random.default_rng(0))
    assert list(table[thermal.SUMMARY_COLUMNS].columns) == [
        "area", "season", "epoch", "class", "lst_median_c", "ci_low_c", "ci_high_c",
        "relative_heat_c", "n_scenes", "n_pixels"]
    assert set(table["class"]) == {"water", "built_up", "bare_reclaimed", "vegetation"}
    vegetation = table.set_index("class").loc["vegetation"]
    assert np.isnan(vegetation["lst_median_c"]) and vegetation["n_pixels"] == 0  # not measured, not zero


def test_transition_change_beyond_stable_land(config):
    before = np.full((60, 60), WATER, np.uint8)
    before[40:] = BUILT                          # land before: rows 40 and below
    after = before.copy()
    after[20:40] = BUILT                          # reclaimed: rows 20 to 39
    # SYNTHETIC: after epoch 2 degrees warmer everywhere (sensor or weather)
    stacks = {"before": synthetic_stack(before, {WATER: 30.0, BUILT: 45.0}, seed=1),
              "after": synthetic_stack(after, {WATER: 30.0, BUILT: 45.0}, seed=2, shift=2.0)}
    maps = {"before": before, "after": after}
    table = thermal.transitions_for("study", "aug_oct", stacks, maps, settings(config),
                                    np.random.default_rng(0)).set_index("group")
    # water became built: +15 degrees of surface, +2 of epoch shift; beyond stable land: +15
    assert table.loc["water_to_built", "change_vs_stable_land_c"] == pytest.approx(15.0, abs=0.01)
    assert table.loc["stable_land", "change_vs_stable_land_c"] == pytest.approx(0.0, abs=0.01)


def test_place_needs_enough_observed_pixels(config):
    classes = coast_map()
    stack = synthetic_stack(classes, {WATER: 30.0, BUILT: 45.0, BARE: 50.0}, scenes=2)
    stack.temperature[0][classes == BUILT] = np.nan   # built side cloudy in scene 0
    scenes = thermal.scene_table(stack, {"built_up": classes == BUILT},
                                 classes == WATER, settings(config))
    assert np.isnan(scenes["lst_c"].iloc[0]) and np.isfinite(scenes["lst_c"].iloc[1])


def test_december_search_keeps_its_own_file(config, monkeypatch):
    """A second search writes search_december.json and never touches search.json."""
    folder = fetch.cache_folder(config)
    folder.mkdir(parents=True)
    main = folder / "search.json"
    main.write_text(json.dumps({"request": {"months": [8, 9, 10]}, "scenes": []}), encoding="utf-8")
    before = main.read_bytes()
    december = thermal.with_changes(config, months=[12])
    fake = [{"sensor": "landsat", "id": "LC08_SYNTH_20201201_02_T1",
             "datetime": "2020-12-01T07:00:00+00:00"}]
    monkeypatch.setattr(fetch, "search_sensor", lambda catalog, sensor, cfg: fake)
    import pystac_client
    monkeypatch.setattr(pystac_client.Client, "open", staticmethod(lambda url: None))
    found = fetch.search_all(december, name="search_december.json", sensors=["landsat"])
    assert found == fake
    assert main.read_bytes() == before
    saved = json.loads((folder / "search_december.json").read_text(encoding="utf-8"))
    assert saved["request"]["months"] == [12] and saved["request"]["sensors"] == ["landsat"]
    assert config["satellite"]["months"] == [8, 9, 10]     # the original is not changed


def test_epochs_must_be_set(config):
    config["analysis"]["before_epoch"] = None
    with pytest.raises(ValueError):
        thermal.epochs_from_config(config)


def test_transition_masks_are_eroded():
    before = np.full((20, 20), WATER, np.uint8)
    after = before.copy()
    after[:, 10:] = BUILT
    masks = thermal.transition_masks(before, after, 2)
    assert masks["water_to_built"][:, 10:12].sum() == 0     # edge removed
    assert masks["water_to_built"][5, 15]


def test_pixels_the_scene_calls_water_are_left_out_of_land(config):
    classes = coast_map()
    stack = synthetic_stack(classes, {WATER: 30.0, BUILT: 45.0, BARE: 50.0}, scenes=1)
    stack.water[0][classes == BUILT] = 1        # SYNTHETIC: built land flooded on that date
    scenes = thermal.scene_table(stack, {"built_up": classes == BUILT}, classes == WATER,
                                 settings(config), {"built_up": 0})
    assert np.isnan(scenes["lst_c"].iloc[0])


def test_tiny_place_is_not_measured(config):
    classes = coast_map()
    stack = synthetic_stack(classes, {WATER: 30.0, BUILT: 45.0, BARE: 50.0}, scenes=1)
    small = np.zeros(classes.shape, bool)
    small[50, 5:10] = True                       # 5 pixels
    scenes = thermal.scene_table(stack, {"small": small}, classes == WATER, settings(config))
    assert np.isnan(scenes["lst_c"].iloc[0])
