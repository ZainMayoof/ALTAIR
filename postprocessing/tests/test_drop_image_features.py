"""VARI feature, contrast flag, humidity as context, and exclusion of low-contrast labels."""

import cv2
import numpy as np
import pandas as pd
import pytest

from altair_post import contracts as C
from altair_post.images import humidity_near, quality, rms_contrast
from altair_post.surfaces import (SHADE, VARI_COLUMN, evaluation_text, rule_classes,
                                  segment_features, superpixels, training_data)
from synthetic_images import scene


def test_vari_is_the_last_column_and_the_others_did_not_move(config):
    image = scene()[:, :, ::-1].copy()
    segments = superpixels(image, config)
    features = segment_features(image, segments)
    assert features.shape[1] == VARI_COLUMN + 1 == 11
    rgb = image.astype(np.float32) / 255
    flat = segments.ravel()
    red = np.bincount(flat, rgb[:, :, 0].ravel()) / np.bincount(flat)
    green = np.bincount(flat, rgb[:, :, 1].ravel()) / np.bincount(flat)
    blue = np.bincount(flat, rgb[:, :, 2].ravel()) / np.bincount(flat)
    assert np.allclose(features[:, 0], red) and np.allclose(features[:, 1], green)
    ok = np.abs(green + red - blue) >= 0.01
    assert np.allclose(features[ok, VARI_COLUMN], ((green - red) / (green + red - blue))[ok])


def test_vari_is_nan_where_the_denominator_vanishes(config):
    image = np.zeros((40, 40, 3), np.uint8)
    image[:] = (100, 50, 150)                      # G + R - B = 0 in 0..1 scale: (50+100-150)=0
    features = segment_features(image, np.zeros((40, 40), int))
    assert np.isnan(features[0, VARI_COLUMN])


def test_rule_classes_are_unchanged_by_the_extra_column(config):
    image = scene()
    segments = superpixels(image, config)
    features = segment_features(image, segments)
    assert (rule_classes(features, config) == rule_classes(features[:, :VARI_COLUMN], config)).all()


def test_vari_rule_can_be_reported_against_excess_green(config):
    image = scene()[:, :, ::-1].copy()                 # scene() is BGR; the features expect RGB
    segments = superpixels(image, config)
    features = segment_features(image, segments)
    green = rule_classes(features, config)
    by_vari = rule_classes(features, config, "vari")
    assert green.shape == by_vari.shape and (by_vari == C.CLASS_IDS["vegetation"]).any()


def test_low_contrast_copy_is_flagged_and_the_original_is_not(config, tmp_path):
    image = scene()
    flat = (128 + (image.astype(float) - image.mean()) * 0.05).astype(np.uint8)   # SYNTHETIC haze
    cv2.imwrite(str(tmp_path / "sharp.jpg"), image)
    cv2.imwrite(str(tmp_path / "hazy.jpg"), flat)
    minimum = config["images"]["min_contrast"]
    assert quality(tmp_path / "sharp.jpg", config)[3] > minimum
    assert quality(tmp_path / "hazy.jpg", config)[3] < minimum
    assert rms_contrast(np.full((5, 5), 99, np.uint8)) == pytest.approx(0.0, abs=1e-9)


def telemetry(rh, times):
    return pd.DataFrame({"time_utc": pd.to_datetime(times, utc=True), "rh_pct": rh})


def test_humidity_context_is_the_nearest_reading_and_never_a_made_up_one(config):
    table = telemetry([50.0, 60.0, np.nan], ["2026-12-10T08:00:00Z", "2026-12-10T08:00:03Z",
                                              "2026-12-10T08:00:09Z"])
    at = pd.Timestamp("2026-12-10T08:00:02Z")
    assert humidity_near(at, table, config) == 60.0
    far = pd.Timestamp("2026-12-10T08:05:00Z")
    assert np.isnan(humidity_near(far, table, config))            # too far from any reading
    assert np.isnan(humidity_near(pd.NaT, table, config))
    assert np.isnan(humidity_near(at, telemetry([np.nan] * 3, table["time_utc"]), config))


def test_labels_on_low_contrast_images_are_left_out_of_training(config, tmp_path):
    run = config["paths"]["runs"] / "SYNTHETIC-labels" / config["ingest"]["images_dir"]
    run.mkdir(parents=True)
    image = scene()
    cv2.imwrite(str(run / "sharp.jpg"), image)
    cv2.imwrite(str(run / "hazy.jpg"), (128 + (image.astype(float) - image.mean()) * 0.05).astype(np.uint8))
    s = config["surfaces"]
    rows = [{"run_id": "SYNTHETIC-labels", "file": f, "segment": k, "class": c,
             "segments": s["segments"], "compactness": s["compactness"]}
            for f in ("sharp.jpg", "hazy.jpg") for k, c in enumerate(["water", "vegetation"])]
    labels = config["paths"]["labels"] / s["labels_file"]
    labels.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(labels, index=False)
    x, y, groups, files, excluded = training_data(config)
    assert excluded == ["hazy.jpg"] and len(y) == 2 and x.shape[1] == VARI_COLUMN + 1
    config["surfaces"]["exclude_low_contrast_labels"] = False
    assert training_data(config)[4] == [] and len(training_data(config)[1]) == 4


def test_the_report_gives_vegetation_f1_for_both_rules(config):
    rng = np.random.default_rng(0)
    x = rng.uniform(0.05, 0.9, (60, 11))
    y = rng.integers(1, 5, 60)
    from altair_post.surfaces import evaluate
    result = evaluate(x, y, np.repeat(np.arange(6), 10), config)
    text = evaluation_text(result, "test")
    assert "excess green against VARI" in text and "Humidity is never used" in text
    assert "rules_vari" in text and SHADE == 6
