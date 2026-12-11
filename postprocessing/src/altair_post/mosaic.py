"""Composite of the descent frames on one common plane, and class fusion across frames.

Neighbouring frames overlap a lot (about 2 per second). Each frame is aligned to a
reference frame with a homography found from matched feature points, so the composite
assumes flat ground: tall buildings will ghost. Two things come out:

- a composite picture (median over the overlapping frames, and a "lowest frame wins"
  version that keeps the sharpest detail). It is for looking at, not for measuring.
- a fused class map: every frame is classified on its own first, and the per-frame
  classes are then voted together. Colours are never averaged before classifying,
  because averaged colours of different surfaces look like a surface that is not there.

The plane is relative to the reference frame. It is not georeferenced.
"""

import warnings

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap

from .contracts import CLASS_COLOURS, CLASS_IDS
from .outputs import Recorder, markdown_table
from .surfaces import load_work_image

NAMES = {v: k for k, v in CLASS_IDS.items()}


def match_homography(a, b, settings):
    """Homography taking points of frame a to frame b, or (None, reason).

    a and b are (keypoints, descriptors). Needs enough matches that survive RANSAC.
    """
    (ka, da), (kb, db) = a, b
    if da is None or db is None or len(da) < 8 or len(db) < 8:
        return None, "too few feature points", 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < settings["match_ratio"] * n.distance]
    if len(good) < settings["min_inliers"]:
        return None, f"only {len(good)} matching points", len(good)
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    h, inliers = cv2.findHomography(src, dst, cv2.RANSAC, settings["ransac_px"])
    if h is None:
        return None, "no homography found", 0
    count = int(inliers.sum())
    if count < settings["min_inliers"] or count / len(good) < settings["min_inlier_ratio"]:
        return None, f"only {count} of {len(good)} matches agree", count
    scale = float(np.sqrt(abs(np.linalg.det(h[:2, :2]))))
    low, high = settings["scale_range"]
    if not low <= scale <= high:
        return None, f"implausible scale step {scale:.2f}", count
    return h, None, count


def priority_order(rows):
    """Frame numbers, best first: lowest height when known, else time order reversed."""
    heights = np.array([r["height_m"] if np.isfinite(r["height_m"]) else np.nan for r in rows], float)
    if np.isfinite(heights).all():
        return list(np.argsort(heights, kind="stable"))
    return list(range(len(rows) - 1, -1, -1))        # later frames are lower in a descent


def register(grays, reference, settings):
    """{frame: (homography to the reference, inliers)} and {frame: reason} for failures."""
    orb = cv2.ORB_create(settings["orb_features"])
    features = [orb.detectAndCompute(g, None) for g in grays]
    features = [(f[0], f[1]) for f in features]
    found = {reference: (np.eye(3), None)}
    failed = {}
    for direction in (1, -1):
        number = reference + direction
        while 0 <= number < len(grays):
            reason, tried = "no aligned neighbour", 0
            for back in range(1, settings["max_skip"] + 1):
                other = number - direction * back
                if other not in found:
                    continue
                h, why, count = match_homography(features[number], features[other], settings)
                tried += 1
                if h is not None:
                    found[number] = (found[other][0] @ h, count)
                    break
                reason = why
            else:
                failed[number] = reason
            number += direction
    return found, failed


def canvas_for(shapes, homographies, settings):
    """Translation and scale that fit every warped frame in max_canvas_px."""
    points = []
    for (rows, columns), h in zip(shapes, homographies):
        corners = np.float32([[0, 0], [columns, 0], [columns, rows], [0, rows]]).reshape(-1, 1, 2)
        points.append(cv2.perspectiveTransform(corners, h).reshape(-1, 2))
    points = np.vstack(points)
    low, high = points.min(axis=0), points.max(axis=0)
    scale = min(1.0, settings["max_canvas_px"] / float((high - low).max()))
    shift = np.array([[scale, 0, -low[0] * scale], [0, scale, -low[1] * scale], [0, 0, 1]])
    width, height = np.ceil((high - low) * scale).astype(int)
    return shift, (int(width), int(height)), scale


def median_composite(colours, masks, step=64):
    """Median of the frames that cover each pixel, in strips to keep memory small."""
    rows = masks[0].shape[0]
    out = np.zeros(colours[0].shape, np.uint8)
    for start in range(0, rows, step):
        stop = min(start + step, rows)
        stack = np.stack([c[start:stop].astype(np.float32) for c in colours])
        stack[~np.stack([m[start:stop] for m in masks])] = np.nan
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            out[start:stop] = np.nan_to_num(np.nanmedian(stack, axis=0)).astype(np.uint8)
    return out


def lowest_composite(colours, masks, order):
    """Each pixel from the best-ranked frame that covers it."""
    out = np.zeros(colours[0].shape, np.uint8)
    filled = np.zeros(masks[0].shape, bool)
    for number in order:
        take = masks[number] & ~filled
        out[take] = colours[number][take]
        filled |= take
    return out


def fuse_classes(classes, masks, weights, min_frames):
    """Weighted vote per cell. Returns (class map, winning share, number of frames)."""
    votes = np.zeros((len(CLASS_IDS) + 1, *masks[0].shape), np.float32)
    count = np.zeros(masks[0].shape, np.int16)
    for c, m, w in zip(classes, masks, weights):
        count += m
        for value in CLASS_IDS.values():
            votes[value] += w * (m & (c == value))
    total = votes.sum(axis=0)
    fused = votes[1:].argmax(axis=0).astype(np.uint8) + 1
    share = np.divide(votes[1:].max(axis=0), total, out=np.zeros_like(total), where=total > 0)
    fused[(count < min_frames) | (total == 0)] = 0
    return fused, share, count


def empty(reason):
    return {"status": "skipped", "reason": reason, "summary": {"status": "skipped", "reason": reason}}


def run_mosaic(images_result, surfaces_result, info, config):
    settings = config["mosaic"]
    if not settings["enabled"]:
        return empty("switched off in config.yaml"), []
    index, paths = images_result["index"], images_result["paths"]
    rows, files = [], []
    for path, row in zip(paths, index.to_dict("records")):
        classes = surfaces_result["maps"].get(path.name)
        if row["kept"] and classes is not None:
            rows.append({**row, "path": path, "classes": classes})
    rows.sort(key=lambda r: (r["time_utc"] or "", r["file"]))
    if len(rows) < settings["min_frames"]:
        return empty(f"fewer than {settings['min_frames']} kept images with class maps"), []
    images = [load_work_image(r["path"], config) for r in rows]
    grays = [cv2.cvtColor(i, cv2.COLOR_RGB2GRAY) for i in images]
    order = priority_order(rows)
    reference = order[0]
    found, failed = register(grays, reference, settings)
    if len(found) < settings["min_frames"]:
        return empty(f"only {len(found)} frame could be aligned; first reason: "
                     f"{next(iter(failed.values()), 'none')}"), []

    used = sorted(found)
    shift, (width, height), scale = canvas_for([grays[i].shape for i in used],
                                               [found[i][0] for i in used], settings)
    colours, masks, classes_warped, weights = [], [], [], []
    for number in used:
        m = shift @ found[number][0]
        rgb = cv2.warpPerspective(images[number], m, (width, height), flags=cv2.INTER_LINEAR)
        mask = cv2.warpPerspective(np.full(grays[number].shape, 255, np.uint8), m, (width, height),
                                   flags=cv2.INTER_NEAREST) > 0
        mask = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8),
                         iterations=settings["edge_px"]).astype(bool)
        colours.append(rgb)
        masks.append(mask)
        classes_warped.append(cv2.warpPerspective(rows[number]["classes"], m, (width, height),
                                                  flags=cv2.INTER_NEAREST))
        h = rows[number]["height_m"]
        weights.append(1.0 / max(h, 1.0) if settings["weight_by_height"] and np.isfinite(h) else 1.0)
    local_order = [used.index(i) for i in order if i in found]
    median = median_composite(colours, masks)
    lowest = lowest_composite(colours, masks, local_order)
    fused, share, count = fuse_classes(classes_warped, masks, weights, settings["min_frames"])

    covered = fused > 0
    fractions = {NAMES[v]: float((fused == v).sum() / covered.sum()) if covered.any() else None
                 for v in CLASS_IDS.values()}
    agree = []
    for c, m in zip(classes_warped, masks):
        both = m & covered
        agree.append(float((c[both] == fused[both]).mean()) if both.any() else np.nan)
    frame_table = pd.DataFrame(
        [{"file": rows[i]["file"], "status": "aligned" if i in found else "not aligned",
          "reason": "" if i in found else failed.get(i, "not tried"),
          "inliers": found[i][1] if i in found and found[i][1] is not None else np.nan,
          "height_m": rows[i]["height_m"],
          "weight": weights[used.index(i)] if i in found else np.nan,
          "agreement_with_fused": agree[used.index(i)] if i in found else np.nan}
         for i in range(len(rows))])
    ref_row = rows[reference]
    summary = {
        "status": "ok", "reason": None, "frames_used": len(used),
        "frames_not_aligned": len(rows) - len(used), "reference_file": ref_row["file"],
        "reference_height_m": ref_row["height_m"] if np.isfinite(ref_row["height_m"]) else None,
        "plane": "relative to the reference frame, not georeferenced",
        "canvas_px": [width, height], "canvas_scale": scale,
        "median_frames_per_cell": float(np.median(count[covered])) if covered.any() else None,
        "class_fractions": fractions,
        "mean_agreement_of_frames_with_fused": float(np.nanmean(agree)) if np.isfinite(agree).any() else None,
        "low_confidence_share": float((share[covered] < settings["low_confidence_share"]).mean())
        if covered.any() else None,
        "weighting": ("1 / height" if settings["weight_by_height"] and np.isfinite(
            [rows[i]["height_m"] for i in used]).any() else "equal"),
        "limits": ["Alignment assumes flat ground: tall buildings and their edges ghost.",
                   "The composite is derived from several photos. It is for looking at, "
                   "not for measuring.",
                   "The class map is a vote of single-frame classes. Tilt is not estimated, so a "
                   "tilted frame is not down-weighted unless it is also high.",
                   "The plane is not georeferenced: it cannot be compared with a satellite pixel "
                   "until control points tie it to the ground."]}

    recorder = Recorder(config, [*info["inputs"], *(r["path"] for r in rows)], {"mosaic": settings})
    run = info["run_id"]
    for name, picture in [("composite_median.png", median), ("composite_lowest.png", lowest)]:
        path = recorder.path("maps", run, name)
        cv2.imwrite(str(path), picture[:, :, ::-1])
        recorder.done(path)
    path = recorder.path("maps", run, "mosaic_classes.png")
    cv2.imwrite(str(path), fused)
    recorder.done(path)
    recorder.table(frame_table, "tables", run, "mosaic_frames.csv")
    recorder.json(summary, "tables", run, "mosaic.json")
    recorder.text("\n".join([
        "# Composite of the descent frames", "", f"- Code version: {recorder.version}",
        f"- Frames used: {len(used)} of {len(rows)}; reference {ref_row['file']}",
        f"- Plane: {summary['plane']}", "", "## Fused classes", "",
        markdown_table(pd.DataFrame([{"class": k, "share": "not measured" if v is None else f"{v:.0%}"}
                                     for k, v in fractions.items()])), "", "## Limits", "",
        *[f"- {t}" for t in summary["limits"]]]) + "\n", "tables", run, "mosaic.md")
    colours_map = ListedColormap(["white", *[CLASS_COLOURS[n] for n in CLASS_IDS]])
    fig, axes = plt.subplots(1, 4, figsize=(16, 4.4))
    for ax, title, data in [(axes[0], "reference frame", images[reference][..., :]),
                            (axes[1], f"median of {len(used)} frames", median),
                            (axes[2], "lowest frame wins", lowest)]:
        ax.imshow(data if data.shape[0] == height else cv2.warpPerspective(
            data, shift @ found[reference][0], (width, height)))
        ax.set_title(title, fontsize=9)
        ax.axis("off")
    axes[3].imshow(fused, cmap=colours_map, vmin=0, vmax=len(CLASS_IDS), interpolation="nearest")
    axes[3].set_title("fused classes (vote of single frames)", fontsize=9)
    axes[3].axis("off")
    fig.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=CLASS_COLOURS[n], label=n) for n in CLASS_IDS],
               loc="lower center", ncol=len(CLASS_IDS), frameon=False, fontsize=8)
    fig.suptitle("Composite on the reference frame's plane: derived from several photos, "
                 "not georeferenced", fontsize=10)
    recorder.figure(fig, "figures", run, "mosaic.png")
    return {"status": "ok", "reason": None, "summary": summary, "median": median, "lowest": lowest,
            "fused": fused, "count": count, "frames": frame_table}, recorder.written
