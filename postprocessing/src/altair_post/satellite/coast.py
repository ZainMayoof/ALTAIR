"""Coast and tide checks. Report only: nothing here changes a class map or a result.

Bahrain Bay has wide shallow flats, so the water edge depends on the tide. Three checks:
1. the area that is water in some scenes and land in others ("sometimes-water"), and how much of the
   water-to-land change lies inside it;
2. the spread of the per-scene water fraction in each year (min, median, max);
3. water fraction against tide height, only if a tide table was provided. Nothing is downloaded.
"""

import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch

from ..outputs import Recorder, markdown_table
from .analysis import class_image, class_legend
from .classify import BARE, BUILT, WATER
from .report import scale_bar
from .stacks import Archive


def in_band(occurrence, band):
    """True where the share of water scenes is inside the band (both ends included)."""
    return np.isfinite(occurrence) & (occurrence >= band[0]) & (occurrence <= band[1])


def sometimes_water_rows(occurrence, before_classes, after_classes, band, resolution_m):
    """Hectares of sometimes-water per epoch, and the water-to-land change inside it."""
    hectares = resolution_m ** 2 / 10000
    inside = {k: in_band(v, band) for k, v in occurrence.items()}
    observed = {k: int(np.isfinite(v).sum()) for k, v in occurrence.items()}
    rows = [{"quantity": f"sometimes-water area, {k} epoch (ha)", "value": inside[k].sum() * hectares}
            for k in inside]
    rows += [{"quantity": f"sometimes-water share of observed area, {k} epoch (%)",
              "value": 100.0 * inside[k].sum() / max(observed[k], 1)} for k in inside]
    either = inside["before"] | inside["after"]
    moved = (before_classes == WATER) & np.isin(after_classes, [BUILT, BARE])
    total = moved.sum() * hectares
    rows.append({"quantity": "water to built-up or bare change (ha)", "value": total})
    rows.append({"quantity": "of which inside sometimes-water in either epoch (ha)",
                 "value": (moved & either).sum() * hectares})
    rows.append({"quantity": "of which inside sometimes-water in either epoch (%)",
                 "value": 100.0 * (moved & either).sum() / moved.sum() if moved.any() else np.nan})
    return rows, either


def scene_water_table(stack, min_observed_share):
    """One row per scene: date, observed share of the area, water fraction of the observed part."""
    rows = []
    for date, scene_id, water in zip(stack.dates, stack.ids, stack.water):
        observed = np.isfinite(water)
        share = observed.mean()
        fraction = 100.0 * np.nansum(water) / observed.sum() if observed.any() else np.nan
        rows.append({"scene_id": scene_id, "date": date, "observed_share": share,
                     "water_pct": fraction, "used_in_spread": bool(share >= min_observed_share)})
    return pd.DataFrame(rows)


def yearly_spread(scenes):
    """Min, median and max of the per-scene water fraction in each year."""
    kept = scenes[scenes["used_in_spread"]].copy()
    kept["year"] = kept["date"].str[:4].astype(int)
    grouped = kept.groupby("year")["water_pct"]
    return pd.DataFrame({"scenes": grouped.size(), "water_pct_min": grouped.min(),
                         "water_pct_median": grouped.median(),
                         "water_pct_max": grouped.max()}).reset_index()


def read_tide(folder):
    """All tide tables in the folder as one frame, or None if there are none."""
    files = sorted(folder.glob("*.csv")) if folder.is_dir() else []
    if not files:
        return None, []
    tables = []
    for path in files:
        table = pd.read_csv(path)
        missing = [c for c in ["time_utc", "height_m"] if c not in table.columns]
        if missing:
            raise ValueError(f"{path.name}: missing columns {missing}")
        table["time_utc"] = pd.to_datetime(table["time_utc"], utc=True, format="ISO8601")
        if "station" not in table.columns:
            table["station"] = path.stem
        tables.append(table[["time_utc", "height_m", "station"]])
    return pd.concat(tables).sort_values("time_utc").reset_index(drop=True), files


def attach_tide(scenes, tide, max_gap_min):
    """Tide height at the closest reading to each scene, only if within max_gap_min."""
    when = pd.to_datetime(scenes["date"] + "T" + scenes["time_utc"], utc=True)
    heights, gaps = [], []
    for t in when:
        gap = (tide["time_utc"] - t).abs()
        i = gap.idxmin()
        minutes = gap[i].total_seconds() / 60
        gaps.append(minutes)
        heights.append(tide.loc[i, "height_m"] if minutes <= max_gap_min else np.nan)
    out = scenes.copy()
    out["tide_height_m"], out["tide_gap_min"] = heights, gaps
    return out


def sometimes_figure(config, class_map, mask, epochs, band, flag):
    fig, ax = plt.subplots(figsize=(8, 8))
    ax.imshow(class_image(class_map), interpolation="nearest")
    ax.contourf(mask.astype(float), levels=[0.5, 1.5], colors="none", hatches=["////"])
    ax.axis("off")
    scale_bar(ax, config["satellite"]["landsat"]["resolution_m"], class_map.shape[0])
    ax.legend(handles=[*class_legend(), Patch(facecolor="white", edgecolor="black", hatch="////",
                                              label=f"sometimes-water ({band[0]} to {band[1]} of scenes)")],
              loc="lower center", bbox_to_anchor=(0.5, -0.12), ncol=3, frameon=False, fontsize=8)
    ax.set_title(f"{config['aoi']['name']}: Landsat classes {epochs['after'][0]} to {epochs['after'][1]} "
                 f"with sometimes-water in either epoch hatched{flag}", fontsize=9)
    return fig


def spread_figure(config, spread, flag):
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.fill_between(spread["year"], spread["water_pct_min"], spread["water_pct_max"],
                    color="#56b4e9", alpha=0.35, label="min to max of scenes in the year")
    ax.plot(spread["year"], spread["water_pct_median"], color="#0072b2", marker="o", ms=3,
            label="median of scenes")
    ax.set_xlabel("year (August to October scenes, Landsat)")
    ax.set_ylabel("water, % of the observed area")
    ax.set_title(f"{config['aoi']['name']}: spread of per-scene water fraction{flag}", fontsize=10)
    ax.legend(frameon=False)
    return fig


def tide_figure(matched):
    fig, ax = plt.subplots(figsize=(6, 4.5))
    ax.scatter(matched["tide_height_m"], matched["water_pct"], color="#0072b2")
    ax.set_xlabel("tide height at scene time (m, as given in the tide table)")
    ax.set_ylabel("water, % of the observed area")
    ax.set_title("Per-scene water fraction against tide height", fontsize=10)
    return fig


def report_text(rows, band, epochs, spread, tide_note, version):
    table = markdown_table(pd.DataFrame(rows))
    swing = spread.assign(range_pct=spread["water_pct_max"] - spread["water_pct_min"])
    widest = swing.loc[swing["range_pct"].idxmax()] if len(swing) else None
    lines = ["# Coast and tide checks", "",
             f"Code version {version}. Epochs {epochs['before']} and {epochs['after']} (Landsat, 30 m).", "",
             f"## Sometimes-water ({band[0]} to {band[1]} of scenes were water)", "",
             table, "",
             "Sometimes-water is a warning layer, not a class: it is not in the change matrix. Where a "
             "water-to-land change lies inside it, the edge may have moved with the tide, not only with "
             "reclamation.", "",
             "## Spread of the per-scene water fraction", ""]
    if widest is not None:
        lines.append(f"{len(spread)} years with usable scenes. The widest spread between scenes of one year is "
                     f"{widest['range_pct']:.1f} percentage points in {int(widest['year'])}. "
                     "A change smaller than this spread cannot be told from tide or scene differences.")
    else:
        lines.append("not measured: no scene had enough clear area.")
    lines += ["", "## Tide height", "", tide_note, ""]
    return "\n".join(lines)


def run_coast_check(config):
    settings = config["coast_check"]
    band = settings["sometimes_water"]
    tables = config["paths"]["tables"] / "satellite"
    maps = config["paths"]["maps"]
    summary_path = tables / "change_summary.json"
    needed = [summary_path, maps / "composite_before.npz", maps / "composite_after.npz",
              maps / "classes_forest_before.npz", maps / "classes_forest_after.npz"]
    missing = [p.name for p in needed if not p.exists()]
    if missing:
        raise FileNotFoundError(f"run the change stage first (missing {', '.join(missing)})")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    epochs = summary["epochs"]
    flag = "" if summary.get("epochs_approved") else " (epochs not yet approved)"

    occurrence = {k: np.load(maps / f"composite_{k}.npz")["occurrence"] for k in epochs}
    classes = {k: np.load(maps / f"classes_forest_{k}.npz")["classes"] for k in epochs}
    recorder = Recorder(config, [*needed], {"coast_check": settings, "epochs": epochs})
    resolution = config["satellite"]["landsat"]["resolution_m"]
    rows, either = sometimes_water_rows(occurrence, classes["before"], classes["after"], band, resolution)
    recorder.table(pd.DataFrame(rows), "tables", "satellite", "coast_sometimes_water.csv")
    mask_path = recorder.path("maps", "coast_sometimes_water.npz")
    np.savez_compressed(mask_path, mask=either.astype(np.uint8))
    recorder.done(mask_path)
    recorder.figure(sometimes_figure(config, classes["after"], either, epochs, band, flag),
                    "figures", "satellite", "coast_sometimes_water.png")

    archive = Archive.from_disk(config)
    years = (int(archive.log["date"].str[:4].min()), int(archive.log["date"].str[:4].max()))
    stack = archive.stack("landsat", years)
    scenes = scene_water_table(stack, settings["min_observed_share"])
    recorder.inputs += archive.paths(stack.ids)
    spread = yearly_spread(scenes)

    log = archive.log.set_index("scene_id")
    scenes["time_utc"] = [log.loc[i, "time_utc"] for i in scenes["scene_id"]]
    tide, tide_files = read_tide(config["_root"] / settings["tide_folder"])
    if tide is None:
        tide_note = (f"not measured: no tide table in {settings['tide_folder']}. Provide a CSV with "
                     "time_utc, height_m and station; nothing is downloaded.")
    else:
        recorder.inputs += tide_files
        scenes = attach_tide(scenes, tide, settings["tide_max_gap_min"])
        matched = scenes[scenes["tide_height_m"].notna() & scenes["used_in_spread"]]
        if len(matched) < 3:
            tide_note = (f"not measured: only {len(matched)} scenes have a tide reading within "
                         f"{settings['tide_max_gap_min']} minutes.")
        else:
            r = float(np.corrcoef(matched["tide_height_m"], matched["water_pct"])[0, 1])
            tide_note = (f"{len(matched)} scenes matched to a tide reading within "
                         f"{settings['tide_max_gap_min']} minutes. Correlation of water fraction with tide "
                         f"height: {r:.2f}. A description of these scenes, not a tide correction.")
            recorder.figure(tide_figure(matched), "figures", "satellite", "coast_tide.png")
    recorder.json({"tide_status": "not measured" if tide_note.startswith("not measured") else "measured",
                   "tide_note": tide_note, "sometimes_water_band": band},
                  "tables", "satellite", "coast_check.json")
    recorder.table(scenes, "tables", "satellite", "coast_scene_water.csv")
    recorder.table(spread, "tables", "satellite", "coast_yearly_spread.csv")
    recorder.figure(spread_figure(config, spread, flag), "figures", "satellite", "coast_yearly_spread.png")
    recorder.text(report_text(rows, band, epochs, spread, tide_note, recorder.version),
                  "tables", "satellite", "coast_check.md")
    return recorder.written
