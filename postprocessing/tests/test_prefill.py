"""Pre-labelling from the satellite map. All data are SYNTHETIC."""

import numpy as np
import pandas as pd
from rasterio.transform import from_origin

from altair_post import surfaces
from altair_post.contracts import CLASS_IDS
from altair_post.satellite.grid import Grid


def scene():
    """A 20 x 40 'photo' on a ground grid of 1 m cells: left half water, right half built-up."""
    segments = np.zeros((20, 40), int)
    segments[:, 20:] = 1
    geo = {"warp": np.eye(3), "transform": from_origin(0, 20, 1, 1)}
    satellite = np.zeros((20, 40), np.uint8)
    satellite[:, :20], satellite[:, 20:] = CLASS_IDS["water"], CLASS_IDS["built_up"]
    return segments, geo, satellite, Grid("EPSG:32639", 1.0, 0.0, 20.0, 40, 20)


def test_suggestion_is_the_majority_satellite_class_under_each_patch():
    segments, geo, satellite, grid = scene()
    found = surfaces.suggest_from_map(segments, geo, None, 1.0, satellite, grid, 0.5)
    assert found == {0: "water", 1: "built_up"}


def test_patch_outside_the_satellite_map_or_unclassified_gets_no_suggestion():
    segments, geo, satellite, grid = scene()
    satellite[:, 20:] = 0                               # right half not classified
    found = surfaces.suggest_from_map(segments, geo, None, 1.0, satellite, grid, 0.5)
    assert found == {0: "water"}
    shifted = {**geo, "transform": from_origin(100, 20, 1, 1)}      # photo far off the map
    assert surfaces.suggest_from_map(segments, shifted, None, 1.0, satellite, grid, 0.5) == {}


def test_a_suggestion_is_saved_only_after_confirmation():
    chosen, sources = {}, {}
    suggestions = {0: "water", 1: "built_up"}
    assert not surfaces.apply_key(chosen, sources, suggestions, 0, "z")     # unrelated key
    assert chosen == {} and sources == {}
    assert surfaces.apply_key(chosen, sources, suggestions, 0, surfaces.CONFIRM_KEY)
    assert chosen == {0: "water"} and sources == {0: "prefill_confirmed"}
    assert not surfaces.apply_key(chosen, sources, suggestions, 5, surfaces.CONFIRM_KEY)  # none there


def test_changing_a_suggestion_makes_it_a_human_label():
    chosen, sources = {}, {}
    surfaces.apply_key(chosen, sources, {0: "water"}, 0, "b")
    assert chosen == {0: "bare_reclaimed"} and sources == {0: "human"}
    surfaces.apply_key(chosen, sources, {0: "water"}, 0, "x")
    assert chosen == {} and sources == {}


def test_labels_file_gets_a_source_column_and_old_rows_count_as_human(config):
    old = pd.DataFrame({"run_id": ["r"], "file": ["a.jpg"], "segment": [1], "class": ["water"],
                        "segments": [300], "compactness": [10.0]})
    path = config["paths"]["labels"] / config["surfaces"]["labels_file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    old.to_csv(path, index=False)
    table, _ = surfaces.load_labels(config)
    assert table["label_source"].tolist() == ["human"]
    rows = surfaces.label_rows("r", "b.jpg", {2: "water", 3: "built_up"}, {2: "prefill_confirmed"},
                               config["surfaces"])
    assert rows["label_source"].tolist() == ["prefill_confirmed", "human"]


def test_training_can_use_human_labels_only(config):
    import cv2
    run = config["paths"]["runs"] / "SYNTHETIC-prefill" / config["ingest"]["images_dir"]
    run.mkdir(parents=True)
    rng = np.random.default_rng(0)
    cv2.imwrite(str(run / "a.jpg"), rng.integers(0, 255, (60, 80, 3), dtype=np.uint8))
    s = config["surfaces"]
    rows = [{"run_id": "SYNTHETIC-prefill", "file": "a.jpg", "segment": k, "class": c,
             "segments": s["segments"], "compactness": s["compactness"], "label_source": src}
            for k, c, src in [(0, "water", "human"), (1, "vegetation", "prefill_confirmed"),
                              (2, "built_up", "human")]]
    path = config["paths"]["labels"] / s["labels_file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    assert len(surfaces.training_data(config)[1]) == 3
    assert len(surfaces.training_data(config, human_only=True)[1]) == 2


def test_warning_text_is_the_one_in_the_instructions():
    assert surfaces.PREFILL_WARNING == ("CanSat labels partly seeded from the satellite map: "
                                        "agreement may be inflated")
