"""Scan the coast for a control area: a stretch that was NOT reclaimed.

A control coast is processed exactly like Bahrain Bay. Any change found there is
method error (sensors, weather, tide, classifier), so it sets the size a change
must beat. That only works if nothing was really reclaimed there.

How the scan works, in plain words:
1. One large Landsat window around the north half of Bahrain is read for every
   accepted scene of the two approved epochs (only green, SWIR1 and the quality
   band: enough to map water).
2. Each scene gets a water mask (the same MNDWI and Otsu rule as the main study),
   and each epoch gets a water map: water in at least half of its scenes.
3. The area is cut into 5 x 5 km windows. Windows with both sea and land are
   coasts. For each, we measure how much water became land and how much land
   became water between the epochs.
4. The pass rules in config.yaml (control_scan) were fixed before the scan was
   run. Passing windows are listed nearest to Bahrain Bay first.
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from rasterio.crs import CRS
from rasterio.warp import transform, transform_bounds

from ..outputs import Recorder, markdown_table
from .classify import water_mask
from .fetch import cache_folder, read_window, save_scene
from .grid import Grid
from .preprocess import bit_set, landsat_reflectance, read_dn

BANDS = ["green", "swir1", "qa"]


def scan_grid(config):
    """30 m Landsat grid over the scan box, edges on the Landsat 15 m offset."""
    box = config["control_scan"]["bbox"]
    left, bottom, right, top = transform_bounds("EPSG:4326", config["crs"], box["west"],
                                                box["south"], box["east"], box["north"])
    res = config["satellite"]["landsat"]["resolution_m"]
    offset = config["satellite"]["landsat"]["grid_offset_m"]
    left = math.floor((left - offset) / res) * res + offset
    top = math.ceil((top - offset) / res) * res + offset
    right = math.ceil((right - offset) / res) * res + offset
    bottom = math.floor((bottom - offset) / res) * res + offset
    return Grid(CRS.from_string(config["crs"]).to_string(), res, left, top,
                round((right - left) / res), round((top - bottom) / res))


def scan_folder(config):
    return config["paths"]["satellite_cache"] / "control_scan" / "landsat"


def epoch_scenes(config):
    """Accepted Landsat scenes of both approved epochs, from the study-area scene log.

    The cloud screening was done over Bahrain Bay; elsewhere the quality band
    still masks cloud pixel by pixel.
    """
    import json

    log = pd.read_csv(config["paths"]["tables"] / "satellite" / "scene_log.csv")
    scenes = {s["id"]: s for s in json.loads(
        (cache_folder(config) / "search.json").read_text(encoding="utf-8"))["scenes"]}
    settings = config["analysis"]
    epochs = {"before": settings["before_epoch"], "after": settings["after_epoch"]}
    year = log["date"].str[:4].astype(int)
    found = {}
    for key, (first, last) in epochs.items():
        chosen = log[(log["sensor"] == "landsat") & log["used"].astype(bool)
                     & year.between(first, last)]
        found[key] = [scenes[i] for i in chosen["scene_id"]]
    return found, epochs


def download(scenes, grid, config):
    """Cache the three bands of each scene over the scan box (original numbers)."""
    from concurrent.futures import ThreadPoolExecutor

    import planetary_computer

    folder = scan_folder(config)
    todo = [s for s in scenes if not (folder / f"{s['id']}.tif").exists()]
    if not todo:
        return {}
    print(f"control scan: downloading {len(todo)} scenes", flush=True)
    failures = {}

    def job(scene):
        try:
            bands = {b: read_window(planetary_computer.sign(scene["bands"][b]), grid)
                     for b in BANDS}
            save_scene(folder / f"{scene['id']}.tif", bands, grid,
                       {"scene_id": scene["id"], "datetime": scene["datetime"]})
        except Exception as error:  # one failed scene must not stop the scan
            failures[scene["id"]] = f"{type(error).__name__}: {error}"[:200]

    with ThreadPoolExecutor(config["control_scan"]["download_workers"]) as pool:
        list(pool.map(job, todo))
    return failures


def scene_water(path, config):
    """1 water, 0 land, NaN masked (fill, cloud, shadow or stripes)."""
    dn = read_dn(path)
    settings = config["satellite"]["landsat"]
    green, swir1 = landsat_reflectance(dn["green"]), landsat_reflectance(dn["swir1"])
    qa = dn["qa"]
    bad = (qa == 0) | bit_set(qa, settings["qa_fill_bit"]) | np.isnan(green) | np.isnan(swir1)
    for bit in settings["qa_cloud_bits"]:
        bad |= bit_set(qa, bit)
    valid = ~bad
    mask, _ = water_mask(green, swir1, valid, config["analysis"])
    return np.where(valid, mask, np.nan)


def water_map(paths, config):
    """Water in at least `water_occurrence` of the scenes; NaN where never seen."""
    stack = np.stack([scene_water(p, config) for p in paths])
    seen = np.isfinite(stack).sum(axis=0)
    occurrence = np.where(seen > 0, np.nansum(stack, axis=0) / np.maximum(seen, 1), np.nan)
    threshold = config["analysis"]["water_occurrence"]
    return np.where(np.isfinite(occurrence), (occurrence >= threshold) * 1.0, np.nan)


def windows(grid, config):
    """Window centres every step_m, as (row slice, column slice, x, y)."""
    settings = config["control_scan"]
    half = round(settings["half_size_m"] / grid.resolution)
    step = round(settings["step_m"] / grid.resolution)
    for row in range(half, grid.height - half + 1, step):
        for column in range(half, grid.width - half + 1, step):
            x = grid.left + column * grid.resolution
            y = grid.top - row * grid.resolution
            yield slice(row - half, row + half), slice(column - half, column + half), x, y


def judge(before, after, settings):
    """Measure one window and give its verdict."""
    both = np.isfinite(before) & np.isfinite(after)
    size = before.size
    observed = both.sum() / size
    gained = ((before == 1) & (after == 0) & both).sum() / size   # water became land
    lost = ((before == 0) & (after == 1) & both).sum() / size     # land became water
    water = (after[both] == 1).mean() if both.any() else np.nan
    low, high = settings["coast_water_share"]
    if observed < settings["min_observed"]:
        verdict = "not judged: too little observed"
    elif not low <= water <= high:
        verdict = "not a coast"
    elif max(gained, lost) <= settings["clean_max_flip"]:
        verdict = "clean"
    elif max(gained, lost) <= settings["acceptable_max_flip"]:
        verdict = "acceptable"
    else:
        verdict = "changed"
    return {"observed_share": observed, "water_share_after": water,
            "water_to_land_pct": 100 * gained, "land_to_water_pct": 100 * lost,
            "water_to_land_ha": gained * size * 0.09, "land_to_water_ha": lost * size * 0.09,
            "verdict": verdict}


def overlaps_study(x, y, config, study_x, study_y):
    reach = config["aoi"]["half_size_m"] + config["control_scan"]["half_size_m"]
    return abs(x - study_x) < reach and abs(y - study_y) < reach


def scan_table(maps, grid, config):
    xs, ys = transform("EPSG:4326", grid.crs, [config["aoi"]["lon"]], [config["aoi"]["lat"]])
    rows = []
    for rows_slice, cols_slice, x, y in windows(grid, config):
        found = judge(maps["before"][rows_slice, cols_slice], maps["after"][rows_slice, cols_slice],
                      config["control_scan"])
        lon, lat = transform(grid.crs, "EPSG:4326", [x], [y])
        if overlaps_study(x, y, config, xs[0], ys[0]):
            found["verdict"] = "overlaps the study area"
        rows.append({"name": f"scan_{lat[0]:.3f}N_{lon[0]:.3f}E".replace(".", "p"),
                     "lat": round(lat[0], 5), "lon": round(lon[0], 5), "x": x, "y": y,
                     "distance_to_bay_km": math.hypot(x - xs[0], y - ys[0]) / 1000, **found})
    table = pd.DataFrame(rows)
    rank = {"clean": 0, "acceptable": 1}
    table["rank"] = table["verdict"].map(rank).fillna(9)
    return table.sort_values(["rank", "distance_to_bay_km"]).drop(columns="rank")


def scan_figure(maps, grid, table, config, epochs):
    fig, ax = plt.subplots(figsize=(11, 11))
    left, bottom, right, top = grid.bounds
    before, after = maps["before"], maps["after"]
    image = np.ones((*after.shape, 3)) * 0.93                      # land: light grey
    image[after == 1] = (0.62, 0.79, 0.88)                          # water now: pale blue
    image[(before == 1) & (after == 0)] = (0.84, 0.37, 0.0)         # water became land
    image[(before == 0) & (after == 1)] = (0.0, 0.45, 0.70)         # land became water
    image[~(np.isfinite(before) & np.isfinite(after))] = (0.74, 0.74, 0.74)
    ax.imshow(image, extent=(left, right, bottom, top), interpolation="nearest")
    colours = {"clean": "#009e73", "acceptable": "#f0e442", "changed": "#cc79a7"}
    half = config["control_scan"]["half_size_m"]
    for row in table.itertuples():
        if row.verdict not in colours:
            continue
        ax.add_patch(plt.Rectangle((row.x - half, row.y - half), 2 * half, 2 * half, fill=False,
                                   edgecolor=colours[row.verdict], linewidth=1.6,
                                   linestyle="-" if row.verdict != "changed" else ":"))
    xs, ys = transform("EPSG:4326", grid.crs, [config["aoi"]["lon"]], [config["aoi"]["lat"]])
    a = config["aoi"]["half_size_m"]
    ax.add_patch(plt.Rectangle((xs[0] - a, ys[0] - a), 2 * a, 2 * a, fill=False,
                               edgecolor="black", linewidth=2.2))
    ax.text(xs[0], ys[0] + a + 300, "Bahrain Bay (study)", ha="center", fontsize=9)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=c, label=l) for c, l in [
        ((0.84, 0.37, 0.0), "water became land"), ((0.0, 0.45, 0.70), "land became water"),
        ((0.62, 0.79, 0.88), f"water {epochs['after'][0]}-{epochs['after'][1]}"),
        ((0.74, 0.74, 0.74), "not observed")]]
    handles += [plt.Line2D([], [], color=c, linewidth=2, label=f"window: {v}")
                for v, c in colours.items()]
    ax.legend(handles=handles, loc="lower left", fontsize=8, framealpha=0.9)
    ax.plot([left + 1000, left + 6000], [bottom + 1000] * 2, color="black", linewidth=4)
    ax.text(left + 1000, bottom + 1400, "5 km", fontsize=8)
    ax.set_xlabel("easting (m)")
    ax.set_ylabel("northing (m)")
    ax.ticklabel_format(useOffset=False, style="plain")
    ax.set_title(f"Control coast scan: Landsat water {epochs['before'][0]}-{epochs['before'][1]} "
                 f"against {epochs['after'][0]}-{epochs['after'][1]} (Aug to Oct), {config['crs']}",
                 fontsize=10)
    return fig


def summary_text(table, epochs, counts, failures, config, version):
    s = config["control_scan"]
    shown = table[table["verdict"].isin(["clean", "acceptable", "changed"])]
    columns = ["name", "lat", "lon", "distance_to_bay_km", "water_share_after",
               "water_to_land_ha", "land_to_water_ha", "verdict"]
    best = table[table["verdict"].isin(["clean", "acceptable"])]
    lines = ["# Control coast scan", "", f"- Code version {version}",
             f"- Epochs: before {epochs['before']} ({counts['before']} scenes), "
             f"after {epochs['after']} ({counts['after']} scenes); Landsat, months "
             f"{config['satellite']['months']}",
             f"- Windows {2 * s['half_size_m'] / 1000:g} x {2 * s['half_size_m'] / 1000:g} km, "
             f"every {s['step_m'] / 1000:g} km; coast = water share between "
             f"{s['coast_water_share'][0]} and {s['coast_water_share'][1]}",
             f"- Rules fixed before the scan: clean if water-to-land and land-to-water are each at "
             f"most {100 * s['clean_max_flip']:g}% of the window; acceptable at most "
             f"{100 * s['acceptable_max_flip']:g}%",
             f"- Coastal windows: {len(shown)}; clean {int((table['verdict'] == 'clean').sum())}; "
             f"acceptable {int((table['verdict'] == 'acceptable').sum())}",
             f"- Scenes that failed to download: {len(failures)}", "",
             "## Passing windows, nearest to Bahrain Bay first", "",
             markdown_table(best[columns], 2) if len(best) else "None.", "",
             "## All coastal windows", "", markdown_table(shown[columns], 2), "",
             "## Limits", "",
             "- Only water against land is judged here. A window can pass and still have new "
             "buildings on old land; look at its figure before using it.",
             "- Cloud screening of whole scenes was done over Bahrain Bay; elsewhere only the "
             "quality band masks cloud.",
             "- Tide moves the waterline on flats between scenes; the 50% occurrence rule and "
             "many scenes reduce this, they do not remove it.", ""]
    return "\n".join(lines)


def run_control_scan(config):
    grid = scan_grid(config)
    scenes, epochs = epoch_scenes(config)
    failures = download([s for group in scenes.values() for s in group], grid, config)
    folder = scan_folder(config)
    paths = {k: [folder / f"{s['id']}.tif" for s in group if s["id"] not in failures]
             for k, group in scenes.items()}
    maps = {k: water_map(p, config) for k, p in paths.items()}
    recorder = Recorder(config, [config["paths"]["tables"] / "satellite" / "scene_log.csv",
                                 *paths["before"], *paths["after"]],
                        {"control_scan": config["control_scan"], "epochs": epochs})
    table = scan_table(maps, grid, config)
    recorder.table(table, "tables", "satellite", "control_scan.csv")
    recorder.figure(scan_figure(maps, grid, table, config, epochs),
                    "figures", "satellite", "control_scan.png")
    recorder.text(summary_text(table, epochs, {k: len(p) for k, p in paths.items()}, failures,
                               config, recorder.version),
                  "tables", "satellite", "control_scan.md")
    return recorder.written
