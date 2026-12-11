"""Shade class, the shared window backend, and agreement given two ways."""

import numpy as np
import pandas as pd

from altair_post import contracts as C
from altair_post.plotting import choose_backend
from altair_post.scales import agreement_figures
from altair_post.surfaces import KEYS, SHADE, rule_classes, segment_features, superpixels
from synthetic_images import scene


def test_shade_is_a_cansat_only_class():
    assert C.CLASS_IDS["shade"] == 6 and "shade" not in C.SATELLITE_CLASSES
    assert set(C.CANSAT_ONLY_CLASSES) == {"other", "shade"}
    assert set(C.CLASS_IDS) == set(C.CLASS_LABELS) == set(C.CLASS_COLOURS)
    assert KEYS["s"] == SHADE


def test_dark_ground_is_shade_not_other(config):
    image = np.full((60, 60, 3), 120, np.uint8)
    image[:, :30] = 10                                   # SYNTHETIC deep shadow on the left
    segments = superpixels(image, config)
    classes = rule_classes(segment_features(image, segments), config)[segments]
    assert (classes[:, :25] == SHADE).all() and not (classes == C.CLASS_IDS["other"]).any()


def test_rule_baseline_never_returns_a_satellite_only_or_unknown_class(config):
    image = scene()[0] if isinstance(scene(), tuple) else scene()
    segments = superpixels(image, config)
    found = set(rule_classes(segment_features(image, segments), config))
    assert found <= set(C.CLASS_IDS.values())


def test_backend_follows_the_system_not_the_current_backend():
    assert choose_backend("darwin") == "macosx"
    assert choose_backend("win32") == "TkAgg" and choose_backend("linux") == "TkAgg"


def test_agreement_is_given_with_and_without_unmappable_pixels():
    pixels = pd.DataFrame({
        "cansat_class": ["water", "water", "vegetation", "shade", "other", "built_up"],
        "satellite_class": ["water", "built_up", "vegetation", "water", "bare_reclaimed", "built_up"]})
    result = agreement_figures(pixels)
    assert result["agreement"] == 3 / 6                       # all pixels
    assert result["agreement_mappable"] == 3 / 4              # shade and other left out
    assert result["mappable_pixels"] == 4


def test_agreement_with_no_pixels_is_not_measured():
    assert agreement_figures(pd.DataFrame())["agreement"] is None
