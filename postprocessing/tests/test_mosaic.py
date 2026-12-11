"""Composite and class fusion on SYNTHETIC frames cut from one known textured scene."""

import cv2
import numpy as np
import pandas as pd
import pytest

from altair_post import contracts as C
from altair_post.mosaic import fuse_classes, match_homography, run_mosaic

WATER, BUILT = C.CLASS_IDS["water"], C.CLASS_IDS["built_up"]


def big_scene(size=900, seed=4):
    """SYNTHETIC textured ground: blobs of random colour, water left of the middle, built right."""
    rng = np.random.default_rng(seed)
    image = cv2.GaussianBlur(rng.integers(0, 255, (size, size, 3)).astype(np.uint8), (0, 0), 1.2)
    for _ in range(400):                                   # sharp-edged patches give corners to match
        x, y = rng.integers(0, size - 30, 2)
        w, h = rng.integers(8, 30, 2)
        cv2.rectangle(image, (int(x), int(y)), (int(x + w), int(y + h)),
                      tuple(int(v) for v in rng.integers(0, 255, 3)), -1)
    truth = np.where(np.arange(size)[None, :] < size // 2, WATER, BUILT).astype(np.uint8)
    truth = np.repeat(truth, size, axis=0)
    return image, truth


def frame(image, truth, centre, zoom, size=(320, 240), noise=0, seed=0):
    """A view of the scene: centre (x, y) in scene pixels, zoom > 1 means closer."""
    width, height = size
    m = np.array([[zoom, 0, width / 2 - zoom * centre[0]], [0, zoom, height / 2 - zoom * centre[1]]])
    photo = cv2.warpAffine(image, m, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    classes = cv2.warpAffine(truth, m, size, flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_REFLECT)
    if noise:
        rng = np.random.default_rng(seed)
        photo = np.clip(photo.astype(int) + rng.normal(0, noise, photo.shape), 0, 255).astype(np.uint8)
    return photo, classes


def make_result(config, tmp_path, views, noise=0, heights=None):
    image, truth = big_scene()
    folder = tmp_path / "frames"
    folder.mkdir()
    rows, maps, paths = [], {}, []
    for number, (centre, zoom) in enumerate(views):
        photo, classes = frame(image, truth, centre, zoom, noise=noise, seed=number)
        path = folder / f"f{number:02d}.jpg"
        cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 98])
        paths.append(path)
        maps[path.name] = classes
        rows.append({"run_id": "SYNTHETIC", "file": path.name, "time_utc": f"2026-12-10T08:00:{number:02d}Z",
                     "height_m": heights[number] if heights else np.nan, "kept": True,
                     "sharpness": 100.0})
    info = {"run_id": "SYNTHETIC", "inputs": []}
    return ({"index": pd.DataFrame(rows), "paths": paths}, {"maps": maps}, info)


VIEWS = [((330, 330), 0.9), ((360, 340), 1.0), ((390, 350), 1.1), ((420, 360), 1.2), ((450, 370), 1.3)]


def test_alignment_recovers_a_known_shift(config):
    image, truth = big_scene()
    a, _ = frame(image, truth, (400, 400), 1.0)
    b, _ = frame(image, truth, (430, 410), 1.0)     # scene moved 30 px right, 10 px down
    orb = cv2.ORB_create(1500)
    h, reason, inliers = match_homography(
        orb.detectAndCompute(cv2.cvtColor(b, cv2.COLOR_RGB2GRAY), None),
        orb.detectAndCompute(cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), None), config["mosaic"])
    assert reason is None and inliers >= config["mosaic"]["min_inliers"]
    point = h @ np.array([160.0, 120.0, 1.0])
    assert point[:2] / point[2] == pytest.approx([160 + 30, 120 + 10], abs=2.0)  # b's centre is a's point 30 right, 10 down


def test_fused_classes_match_the_truth(config, tmp_path):
    result, _ = run_mosaic(*make_result(config, tmp_path, VIEWS), config)
    assert result["status"] == "ok" and result["summary"]["frames_used"] == len(VIEWS)
    fractions = result["summary"]["class_fractions"]
    assert fractions["water"] + fractions["built_up"] == pytest.approx(1.0)
    low = min(c[0] - 160 / z for c, z in VIEWS)             # the scene strip the frames cover,
    high = max(c[0] + 160 / z for c, z in VIEWS)            # and where the water ends (x = 450)
    assert fractions["water"] == pytest.approx((450 - low) / (high - low), abs=0.08)
    assert result["summary"]["mean_agreement_of_frames_with_fused"] > 0.95
    assert result["summary"]["plane"].startswith("relative")


def test_median_composite_is_less_noisy_than_one_frame(config, tmp_path):
    image, truth = big_scene()
    inputs = make_result(config, tmp_path, VIEWS, noise=25)
    result, _ = run_mosaic(*inputs, config)
    clean, _ = frame(image, truth, VIEWS[2][0], VIEWS[2][1])
    single = cv2.imread(str(inputs[0]["paths"][2]))[:, :, ::-1]
    assert single.shape == clean.shape
    covered = result["count"] >= 4
    # noise left in the composite where at least 4 frames overlap: measured against itself,
    # a median of noisy frames varies less from pixel to pixel than one noisy frame
    smooth = cv2.GaussianBlur(result["median"], (0, 0), 1.5).astype(float)
    spread_composite = np.abs(result["median"].astype(float) - smooth)[covered].mean()
    smooth_single = cv2.GaussianBlur(single, (0, 0), 1.5).astype(float)
    assert spread_composite < np.abs(single.astype(float) - smooth_single).mean()


def test_an_unrelated_frame_is_rejected_not_blended(config, tmp_path):
    inputs = make_result(config, tmp_path, VIEWS)
    other = np.random.default_rng(9).integers(0, 255, (240, 320, 3)).astype(np.uint8)
    cv2.imwrite(str(inputs[0]["paths"][1]), other)           # SYNTHETIC unrelated picture
    result, _ = run_mosaic(*inputs, config)
    frames = result["frames"].set_index("file")
    assert frames.loc["f01.jpg", "status"] == "not aligned" and frames.loc["f01.jpg", "reason"]
    assert result["summary"]["frames_not_aligned"] >= 1 and result["summary"]["frames_used"] >= 3


def test_one_frame_skips_cleanly(config, tmp_path):
    result, files = run_mosaic(*make_result(config, tmp_path, VIEWS[:1]), config)
    assert result["status"] == "skipped" and "fewer than" in result["reason"] and not files


def test_lower_frames_weigh_more_in_the_vote():
    masks = [np.ones((4, 4), bool)] * 2
    high, low = np.full((4, 4), WATER, np.uint8), np.full((4, 4), BUILT, np.uint8)
    fused, share, count = fuse_classes([high, low], masks, [1 / 200, 1 / 50], 2)
    assert (fused == BUILT).all() and (count == 2).all() and share[0, 0] == pytest.approx(0.8)


def test_cells_seen_by_too_few_frames_stay_empty():
    masks = [np.array([[True, True]]), np.array([[True, False]])]
    classes = [np.full((1, 2), WATER, np.uint8)] * 2
    fused, _, count = fuse_classes(classes, masks, [1, 1], 2)
    assert fused.tolist() == [[WATER, 0]] and count.tolist() == [[2, 1]]


def test_lowest_frame_is_used_first_for_the_sharp_composite(config, tmp_path):
    heights = [50.0, 40.0, 30.0, 20.0, 10.0]
    inputs = make_result(config, tmp_path, VIEWS, heights=heights)
    result, _ = run_mosaic(*inputs, config)
    assert result["summary"]["reference_file"] == "f04.jpg"    # lowest height is the reference
    assert result["summary"]["weighting"] == "1 / height"
