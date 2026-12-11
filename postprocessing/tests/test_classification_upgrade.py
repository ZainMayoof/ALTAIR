"""Landsat training labels, label-corrected areas, checks and the labelling sheet.

All data here are SYNTHETIC.
"""

import numpy as np
import pandas as pd
import pytest

from altair_post.outputs import Recorder
from altair_post.satellite import analysis, change, validation
from altair_post.satellite.classify import (BARE, BUILT, VEGETATION, WATER, class_fractions,
                                            pure_labels)
from altair_post.satellite.grid import Grid

FINE = Grid("EPSG:32639", 10, 400000.0, 2900000.0, 60, 60)
COARSE = Grid("EPSG:32639", 30, 400000.0, 2900000.0, 20, 20)
LANDSAT = Grid("EPSG:32639", 30, 400015.0, 2899985.0, 19, 19)  # edges on 15 m, like Landsat


def test_pure_pixels_keep_their_class_and_mixed_ones_are_dropped():
    labels = np.full((60, 60), BUILT, np.uint8)
    labels[:, :30] = WATER           # left half water, right half built-up, edge at 300 m
    fractions = class_fractions(labels, FINE, COARSE)
    out = pure_labels(fractions, 0.75)
    assert (out[:, :10] == WATER).all() and (out[:, 10:] == BUILT).all()
    shifted = pure_labels(class_fractions(labels, FINE, LANDSAT), 0.75)
    edge_column = 9                  # this 30 m pixel straddles the edge half and half
    assert (shifted[:, edge_column] == 0).all()
    assert (shifted[:, :edge_column] == WATER).all() and (shifted[:, edge_column + 1:] == BUILT).all()


def synthetic_points(config, class_map, grid, name, truth_of):
    """Points over the map, labelled by a SYNTHETIC 'truth' function of the row."""
    path = validation.make_points(class_map, grid, config, name)
    sheet = pd.read_csv(path)
    rows = ((grid.top - sheet["y"]) // grid.resolution).astype(int)
    sheet["label"] = [truth_of(r) for r in rows]
    sheet.to_csv(path, index=False)
    return sheet


def test_area_estimates_correct_a_biased_map(config):
    grid = Grid("EPSG:32639", 30, 400000.0, 2900000.0, 100, 100)
    class_map = np.full((100, 100), BUILT)
    class_map[:50] = WATER                           # map: rows 0-49 water
    truth = lambda row: "water" if row < 40 else "built-up"  # truth: only rows 0-39 water
    synthetic_points(config, class_map, grid, "SYNTHETIC", truth)
    found = validation.area_estimates(class_map, grid, config, "SYNTHETIC")
    table = found["table"].set_index("class")
    total = 100 * 100 * 0.09
    assert table.loc["water", "mapped_ha"] == pytest.approx(total / 2)
    # true water share is 40%: the estimate must land near it, inside its own interval
    assert table.loc["water", "adjusted_ha"] == pytest.approx(0.4 * total, rel=0.08)
    assert table.loc["water", "ci_low_ha"] < 0.4 * total < table.loc["water", "ci_high_ha"]
    assert table.loc["water", "producers_accuracy"] == pytest.approx(1.0)
    assert table.loc["water", "users_accuracy"] == pytest.approx(0.8, abs=0.08)
    assert found["overall"] == pytest.approx(0.9, abs=0.05)
    assert "Olofsson" in found["estimator"]


def test_no_labels_means_not_measured(config):
    grid = Grid("EPSG:32639", 30, 400000.0, 2900000.0, 50, 50)
    class_map = np.full((50, 50), WATER)
    class_map[25:] = BARE
    validation.make_points(class_map, grid, config, "SYNTHETIC")
    assert validation.area_estimates(class_map, grid, config, "SYNTHETIC") is None


def test_verdict_uses_corrected_areas_when_both_epochs_are_labelled():
    areas = pd.DataFrame([
        {"method": "forest", "class": c, "change_ha": ch, "compared_area_ha": 1000,
         "bootstrap_low_ha": ch - 5, "bootstrap_high_ha": ch + 5, "boundary_error_ha": 1}
        for c, ch in [("water", -100), ("built-up + bare/reclaimed", 100)]])
    adjusted = pd.DataFrame([
        {"epoch": e, "method": "forest", "class": c, "adjusted_ha": v, "se_ha": 20}
        for e, c, v in [("before", "water", 500), ("after", "water", 490),
                        ("before", "built-up + bare/reclaimed", 400),
                        ("after", "built-up + bare/reclaimed", 410)]])
    without = analysis.verdict(areas, [], "forest")
    assert without["water"]["beyond_error"] and "no human labels" in without["water"]["basis"]
    found = analysis.verdict(areas, [], "forest", adjusted)
    # corrected change is only -10 ha with about +-55 ha of sampling error: not beyond error
    assert not found["water"]["beyond_error"]
    assert "human labels" in found["water"]["basis"]


def test_vegetation_on_former_water_is_flagged(config):
    after = np.full((10, 10), BUILT)
    after[0:2] = VEGETATION          # was water before
    after[8:10] = VEGETATION         # was land before
    water_before = np.zeros((10, 10))
    water_before[:3] = 1
    occurrence = {"before": np.where(water_before == 1, 1.0, 0.0), "after": np.zeros((10, 10))}
    table = change.vegetation_check({"forest": after}, water_before, occurrence,
                                    config["coast_check"]["sometimes_water"], 30)
    table = table.set_index("place")
    assert table.loc["water in the before epoch", "vegetation_ha"] == pytest.approx(20 * 0.09)
    assert "needs checking" in table.loc["water in the before epoch", "note"]
    assert table.loc["land in both epochs", "note"] == ""
    assert table["share_of_vegetation_pct"].sum() == pytest.approx(100)


def test_map_comparison_counts_built_bare_swaps():
    first = np.array([[WATER, BUILT, BUILT, BARE]])
    second = np.array([[WATER, BARE, BUILT, BUILT]])
    row = change.compare_maps(first, second)
    assert row["agreement_pct"] == pytest.approx(50)
    assert row["built_bare_swap_pct_of_land"] == pytest.approx(200 / 3)


def test_water_loss_note_splits_tidal_from_dry():
    then = np.full((4, 4), WATER)
    now = np.full((4, 4), BARE)
    occurrence = np.zeros((4, 4))
    occurrence[:2] = 0.5             # sometimes water: half the scenes
    note = change.water_loss_note((then, now, occurrence), [0.2, 0.8]).set_index("part")
    assert note.iloc[0]["area_ha"] == pytest.approx(16 * 0.01)
    assert note.loc["of which sometimes water in recent scenes (tide or index)",
                    "area_ha"] == pytest.approx(8 * 0.01)


def test_labelling_sheet_has_links_pictures_and_page(config):
    grid = Grid("EPSG:32639", 30, 400000.0, 2900000.0, 40, 40)
    fine = Grid("EPSG:32639", 10, 400000.0, 2900000.0, 120, 120)
    class_map = np.full((40, 40), WATER)
    class_map[20:] = BUILT
    config["analysis"]["validation"]["points_per_epoch"] = 24
    config["analysis"]["validation"]["min_per_class"] = 5
    validation.make_points(class_map, grid, config, "SYNTHETIC")
    rng = np.random.default_rng(0)
    recorder = Recorder(config, [], {})
    validation.chip_pages({"Landsat 30 m": (rng.random((6, 40, 40)) * 0.3, grid),
                           "Sentinel-2 10 m": (rng.random((6, 120, 120)) * 0.3, fine)},
                          config, "SYNTHETIC", "after", recorder, after_epoch=True)
    links = pd.read_csv(config["paths"]["tables"] / "satellite" / "labelling" /
                        "points_SYNTHETIC_links.csv")
    assert len(links) == 24 and links["google_maps_satellite"].str.startswith("https://").all()
    page = (config["paths"]["figures"] / "satellite" / "labelling" /
            "labelling_SYNTHETIC.html").read_text(encoding="utf-8")
    assert page.count("data:image/png;base64") == 48 and "points_SYNTHETIC.csv" in page
    pages = list((config["paths"]["figures"] / "satellite" / "labelling").glob("SYNTHETIC_*.png"))
    assert len(pages) == 2
