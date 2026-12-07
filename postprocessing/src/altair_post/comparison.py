"""CanSat classes against satellite classes, on the satellite's own pixels (hypothesis H2).

The CanSat map is turned into class fractions inside each satellite pixel. Here each pixel's
CanSat majority class is set beside the satellite class. The CanSat checks what is inside a
satellite pixel; it does not measure change and does not validate the change analysis.
The satellite map has four classes, the CanSat map six ("other" and "shade" exist only in
photos), so agreement is given twice: with and without pixels the satellite cannot represent.
"""

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .contracts import (CANSAT_ONLY_CLASSES, CLASS_COLOURS, CLASS_IDS, SATELLITE_CLASSES)

NAMES = {v: k for k, v in CLASS_IDS.items()}
SOURCES = {"sentinel2": 10, "landsat": 30}
SHIFT_DIRECTIONS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]


def pixel_table(level, satellite_map, grid, shift=(0.0, 0.0)):
    """One row per covered satellite pixel: CanSat fractions, majority, purity, satellite class.

    level: (class fractions, covered mask, transform) from scales.fractions.
    shift: metres (east, north) the CanSat map is moved before comparing.
    """
    stack, covered, transform = level
    rows = []
    for r, c in zip(*np.nonzero(covered)):
        x, y = transform @ (c + 0.5, r + 0.5)
        column = int((x - shift[0] - grid.left) // grid.resolution)
        row = int((grid.top - (y - shift[1])) // grid.resolution)
        if not (0 <= row < grid.height and 0 <= column < grid.width) or not satellite_map[row, column]:
            continue
        share = stack[:, r, c]
        rows.append({"x": x, "y": y, "purity": float(share.max()),
                     "cansat_class": NAMES[int(share.argmax()) + 1],
                     "satellite_class": NAMES[int(satellite_map[row, column])],
                     **{f"fraction_{n}": float(share[i]) for i, n in enumerate(CLASS_IDS)}})
    return pd.DataFrame(rows)


def overall_agreement(pixels):
    """(all pixels, excluding pixels whose CanSat majority is other or shade, count of the latter)."""
    if not len(pixels):
        return None, None, 0
    same = pixels["cansat_class"] == pixels["satellite_class"]
    mappable = ~pixels["cansat_class"].isin(CANSAT_ONLY_CLASSES)
    return (float(same.mean()), float(same[mappable].mean()) if mappable.any() else None,
            int(mappable.sum()))


def agreement_matrix(pixels):
    """Rows: satellite class. Columns: CanSat majority class. Counts and row percentages."""
    rows = []
    for name in SATELLITE_CLASSES:
        part = pixels[pixels["satellite_class"] == name]
        counts = part["cansat_class"].value_counts()
        row = {"satellite_class": name, "pixels": len(part)}
        row.update({f"count_{n}": int(counts.get(n, 0)) for n in CLASS_IDS})
        row.update({f"pct_{n}": float(100 * counts.get(n, 0) / len(part)) if len(part) else np.nan
                    for n in CLASS_IDS})
        rows.append(row)
    return pd.DataFrame(rows)


def inside_pixels(pixels):
    """Mean CanSat fraction of each class inside the pixels of each satellite class."""
    rows = []
    for name in SATELLITE_CLASSES:
        part = pixels[pixels["satellite_class"] == name]
        row = {"satellite_class": name, "pixels": len(part)}
        row.update({f"mean_fraction_{n}": float(part[f"fraction_{n}"].mean()) if len(part) else np.nan
                    for n in CLASS_IDS})
        rows.append(row)
    return pd.DataFrame(rows)


def purity_summary(pixels, settings):
    rows = []
    for name in SATELLITE_CLASSES:
        part = pixels[pixels["satellite_class"] == name]
        rows.append({"satellite_class": name, "pixels": len(part),
                     "share_pure": float((part["purity"] >= settings["purity_high"]).mean()) if len(part) else np.nan,
                     "share_mixed": float((part["purity"] < settings["purity_low"]).mean()) if len(part) else np.nan})
    return pd.DataFrame(rows)


def sensitivity(level, satellite_map, grid, distance_m):
    """Overall agreement (all pixels, mappable pixels) with the CanSat map moved in 8 directions."""
    found = []
    for dx, dy in SHIFT_DIRECTIONS:
        norm = float(np.hypot(dx, dy))
        a, b, _ = overall_agreement(pixel_table(level, satellite_map, grid,
                                                (dx / norm * distance_m, dy / norm * distance_m)))
        found.append((a, b))
    first = [a for a, _ in found if a is not None]
    second = [b for _, b in found if b is not None]
    return {"all": [min(first), max(first)] if first else None,
            "mappable": [min(second), max(second)] if second else None}


def scene_dates(map_path):
    """Dates of the scenes a class map was made from, stored in the map file by the change stage.

    None for a map made before the dates were stored: rerun the change stage.
    """
    try:
        with np.load(map_path) as found:
            return sorted(str(d) for d in found["scene_dates"]) if "scene_dates" in found.files else None
    except (OSError, ValueError):
        return None


def stamp_warning(fig, warning):
    """Put a warning on a figure, small and in red, along its bottom edge."""
    if warning:
        fig.text(0.5, 0.005, warning, ha="center", va="bottom", color="#b00000", fontsize=8)


def inside_figure(inside, source, resolution, warning=None):
    fig, ax = plt.subplots(figsize=(7, 4))
    bottom = np.zeros(len(inside))
    for name in CLASS_IDS:
        values = inside[f"mean_fraction_{name}"].fillna(0).to_numpy()
        ax.bar(inside["satellite_class"], values, bottom=bottom, color=CLASS_COLOURS[name], label=name)
        bottom += values
    ax.set_xticks(range(len(inside)))
    ax.set_xticklabels([f"{n}\n({int(p)} px)" for n, p in zip(inside["satellite_class"], inside["pixels"])],
                       fontsize=8)
    ax.set_ylabel("mean share of the CanSat classes inside the pixel")
    ax.set_ylim(0, 1)
    ax.set_title(f"What is inside a {resolution} m {source} pixel, by satellite class", fontsize=10)
    ax.legend(fontsize=7, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.2), frameon=False)
    stamp_warning(fig, warning)
    return fig


def write(recorder, run, name, frame):
    recorder.table(frame, "tables", run, name)


def run_comparison(patches, maps, grids, info, index, config, recorder, extra=None):
    """Tables, figures and a summary for every satellite source that has a map and enough pixels."""
    settings = config["scales"]
    run = info["run_id"]
    times = pd.to_datetime(index["time_utc"].replace("", None), utc=True, format="ISO8601").dropna()
    drop_date = times.min().date().isoformat() if len(times) else None
    summary = {"sources": {}, "drop_date": drop_date,
               "notes": ["The CanSat checks what is inside a satellite pixel. It does not "
                         "measure change and does not validate the change analysis.",
                         "The satellite map has four classes; the CanSat map also has shade and "
                         "glare or unclear, so agreement is given with and without those pixels."]}
    summary.update(extra or {})
    warning = summary.get("label_warning")
    combined = {}
    for source, resolution in SOURCES.items():
        if source not in maps:
            summary["sources"][source] = {"status": "not measured",
                                          "reason": f"no {source} class map from the change stage"}
            continue
        satellite_map, grid = maps[source][0], grids[source]
        tables = [pixel_table(p["levels"][resolution], satellite_map, grid)
                  for p in patches if resolution in p["levels"]]
        pixels = pd.concat([t for t in tables if len(t)], ignore_index=True) if any(len(t) for t in tables) \
            else pd.DataFrame()
        entry = {"resolution_m": resolution, "pixels": len(pixels)}
        dates = scene_dates(maps[source][2])
        entry["scene_dates"] = None if dates is None else [dates[0], dates[-1]]
        entry["scenes"] = None if dates is None else len(dates)
        entry["scene_dates_note"] = None if dates else ("not measured: this class map does not record its "
                                                        "scene dates; rerun the change stage")
        if drop_date and dates:
            drop = pd.Timestamp(drop_date)
            entry["gap_days"] = [int((drop - pd.Timestamp(dates[-1])).days),
                                 int((drop - pd.Timestamp(dates[0])).days)]
        else:
            entry["gap_days"] = None
        if len(pixels) < settings["min_pixels"]:
            entry.update(status="too few satellite pixels to compare",
                         reason=f"{len(pixels)} covered pixels, fewer than min_pixels "
                                f"({settings['min_pixels']}): the side-by-side figure only")
            summary["sources"][source] = entry
            continue
        matrix, inside, purity = agreement_matrix(pixels), inside_pixels(pixels), purity_summary(pixels, settings)
        everything, mappable, count = overall_agreement(pixels)
        entry.update(status="measured", reason=None, agreement_all=everything,
                     agreement_without_other_and_shade=mappable, mappable_pixels=count)
        combined[source] = (matrix, inside, purity)
        shifts = []
        for patch in patches:
            if resolution in patch["levels"]:
                rmse = patch["rmse_m"] if patch.get("rmse_m") is not None and np.isfinite(patch["rmse_m"]) else 0.0
                distance = max(rmse, grid.resolution / 2)
                shifts.append((distance, sensitivity(patch["levels"][resolution], satellite_map, grid, distance)))
        if shifts:
            distance, found = max(shifts, key=lambda s: s[0])
            entry["misregistration_m"] = distance
            entry["agreement_range_all"] = found["all"]
            entry["agreement_range_without_other_and_shade"] = found["mappable"]
            gap = (abs(everything - mappable) if mappable is not None else None)
            width = None if found["all"] is None else found["all"][1] - found["all"][0]
            entry["misregistration_wider_than_difference"] = bool(
                gap is not None and width is not None and width > gap)
        summary["sources"][source] = entry
    if combined:
        for source, (matrix, inside, purity) in combined.items():
            for name, frame in [("agreement", matrix), ("inside_pixels", inside), ("purity_summary", purity)]:
                write(recorder, run, f"{name}_{source}.csv", frame)
            recorder.figure(inside_figure(inside, source, SOURCES[source], warning), "figures", run,
                            f"inside_pixels_{source}.png")
    path = recorder.text(json.dumps(summary, indent=2, default=float) + "\n", "tables", run,
                         "comparison.json")
    return summary
