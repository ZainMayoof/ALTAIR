"""Landsat land surface temperature by place, class and change (no thermal camera flies).

What this stage measures
------------------------
Landsat Collection 2 Level-2 surface temperature: the temperature of the ground,
roof or water surface at the moment of the overpass (about 10:30 local time). It is
NOT air temperature and NOT how comfortable people feel: comfort also depends on air
temperature, humidity, wind, shade and radiation.

Two seasons:
- aug_oct: the same scenes as the land classification (the hottest months).
- december: searched and screened separately (search_december.json and
  scene_log_december.csv), so the land-class archive is never touched. December
  reflectance is never used for classification: December pixels take the land class
  of the August to October map of the same epoch.

Two numbers per place:
- surface temperature in degrees C;
- "relative heat": surface temperature minus the median of open water in the same
  scene. It removes much of the difference between hot and cool days and between
  sensors, so it is the fairer number to compare years with.

Thermal pixels are 100 m (Landsat 8/9) or 120 m (Landsat 5) wide, delivered on a 30 m
grid. Class pixels near a different class are left out (thermal.class_core_erosion_px)
so that a small patch is not mostly measuring its neighbour.
"""

import copy

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import ndimage

from ..outputs import Recorder, markdown_table
from . import change
from .classify import BARE, BUILT, CLASS_KEYS, CLASSES, VEGETATION, WATER
from .fetch import cache_folder, download_all, search_all
from .grid import lonlat_bbox, make_grid
from .report import build_log, scale_bar
from .stacks import Archive

SEASONS = {"aug_oct": "Aug to Oct", "december": "December"}
TITLE = "Landsat land surface temperature, not air temperature"
KELVIN = 273.15
EPOCH_COLOURS = {"before": "#56b4e9", "after": "#d55e00"}     # Okabe-Ito
PLACE_COLOURS = {"water": "#0072b2", "older land": "#009e73", "reclaimed land": "#e69f00"}
SENSOR_NAMES = {"LT04": "Landsat 4", "LT05": "Landsat 5", "LE07": "Landsat 7",
                "LC08": "Landsat 8", "LC09": "Landsat 9"}
# thermal_class_summary.csv: the projection stage reads these columns
SUMMARY_COLUMNS = ["area", "season", "epoch", "class", "lst_median_c", "ci_low_c", "ci_high_c",
                   "relative_heat_c", "n_scenes", "n_pixels"]
TRANSITIONS = ["water_to_built", "water_to_bare", "water_to_vegetation",
               "stable_water", "stable_land"]


# ---------------------------------------------------------------- small helpers

def sensor_of(scene_id):
    return SENSOR_NAMES.get(scene_id[:4], scene_id[:4])


def sensors_text(ids):
    return ", ".join(sorted({sensor_of(i) for i in ids})) or "none"


def with_changes(config, **changes):
    """Deep copy of the configuration with some top-level or satellite keys changed."""
    local = copy.deepcopy({k: v for k, v in config.items() if not k.startswith("_")})
    local.update({k: v for k, v in config.items() if k.startswith("_")})
    for key, value in changes.items():
        if key == "months":
            local["satellite"]["months"] = value
        else:
            local[key] = value
    return local


def core(mask, pixels):
    """The inside of a mask: pixels at least `pixels` away from its edge."""
    if not pixels:
        return mask.copy()
    return ndimage.binary_erosion(mask, iterations=pixels)


def epochs_from_config(config):
    settings = config["analysis"]
    if not (settings["before_epoch"] and settings["after_epoch"]):
        raise ValueError("thermal needs analysis.before_epoch and after_epoch in config.yaml")
    return {"before": list(settings["before_epoch"]), "after": list(settings["after_epoch"])}


def median_or_nan(values):
    values = values[np.isfinite(values)]
    return float(np.median(values)) if values.size else np.nan


# ---------------------------------------------------------------- scenes

def december_epochs(config, epochs):
    """Year windows for December: thermal.december_epochs, else the land-class epochs."""
    chosen = config["thermal"].get("december_epochs") or {}
    return {k: list(chosen.get(k) or years) for k, years in epochs.items()}


def december_archive(config, refresh=False):
    """Landsat scenes of the extra months, kept apart from the August-October archive."""
    settings = config["thermal"]
    local = with_changes(config, months=list(settings["extra_months"]))
    scenes = search_all(local, refresh=refresh, name=settings["december_search_file"],
                        sensors=["landsat"])
    failures = download_all(scenes, local)
    # review=False: scene_review.csv lists August-October scenes only
    log, _, _ = build_log(scenes, failures, local, review=False)
    return Archive(local, log, scenes), log, failures


def control_archive(config, candidate, epochs, refresh=False):
    """Same scene handling as analysis.control_area, without its change bootstrap."""
    local = with_changes(config, aoi=candidate)
    local["satellite"]["coreg_box"] = None
    scenes = search_all(local, refresh=refresh)

    def wanted(scene):
        year = int(scene["datetime"][:4])
        if scene["sensor"] == "worldcover":
            return True
        if scene["sensor"] == "landsat":
            return any(a <= year <= b for a, b in epochs.values())
        return False

    scenes = [s for s in scenes if wanted(s)]
    failures = download_all(scenes, local)
    log, _, _ = build_log(scenes, failures, local, review=False)
    return Archive(local, log, scenes)


def class_maps(archive, epochs, model, config):
    """Epoch stacks, water maps and class maps (primary method), August to October."""
    settings = config["analysis"]
    method = settings["primary_method"]
    stacks = {k: archive.stack("landsat", years) for k, years in epochs.items()}
    missing = [k for k, s in stacks.items() if s is None]
    if missing:
        raise ValueError(f"{config['aoi']['name']}: no accepted Landsat scenes in {missing}")
    water = {k: s.water_map(settings["water_occurrence"]) for k, s in stacks.items()}
    maps = {k: change.classify(method, s.composite(), water[k], model, settings)
            for k, s in stacks.items()}
    return stacks, water, maps


# ---------------------------------------------------------------- places

def class_masks(class_map, erosion):
    return {CLASS_KEYS[name]: core(class_map == value, erosion) for value, name in CLASSES.items()}


def transition_masks(before, after, erosion):
    land = lambda m: np.isin(m, [BUILT, BARE, VEGETATION])
    masks = {"water_to_built": (before == WATER) & (after == BUILT),
             "water_to_bare": (before == WATER) & (after == BARE),
             "water_to_vegetation": (before == WATER) & (after == VEGETATION),
             "stable_water": (before == WATER) & (after == WATER),
             "stable_land": land(before) & land(after)}
    return {k: core(v, erosion) for k, v in masks.items()}


def place_masks(before, after, erosion):
    """Three simple places for the yearly series (defined by the two epochs)."""
    land = lambda m: np.isin(m, [BUILT, BARE, VEGETATION])
    return {"water": core((before == WATER) & (after == WATER), erosion),
            "older land": core(land(before) & land(after), erosion),
            "reclaimed land": core((before == WATER) & land(after), erosion)}


def open_water(class_map, settings):
    return core(class_map == WATER, settings["water_reference_erosion_px"])


# ---------------------------------------------------------------- per-scene values

def scene_table(stack, masks, reference, settings, expect=None):
    """One row per scene and place: median surface temperature and relative heat.

    reference: open-water mask for relative heat (the scene's own water must agree).
    expect: place -> 1 (should be water) or 0 (should be land) in this epoch. Pixels
    whose own scene disagrees (tide, or land not yet built on that date) are left out.
    A place counts in a scene only if enough of its pixels are left with a temperature.
    """
    expect = expect or {}
    rows = []
    for i, (scene_id, date) in enumerate(zip(stack.ids, stack.dates)):
        celsius = stack.temperature[i] - KELVIN
        sea = reference & (stack.water[i] == 1) & np.isfinite(celsius)
        water_c = (float(np.median(celsius[sea]))
                   if sea.sum() >= settings["min_water_reference_px"] else np.nan)
        for place, mask in masks.items():
            total = int(mask.sum())
            if expect.get(place) is not None:
                mask = mask & (stack.water[i] == expect[place])
            values = celsius[mask]
            values = values[np.isfinite(values)]
            enough = (total >= settings["min_place_px"]
                      and values.size >= settings["min_valid_share"] * total)
            lst = float(np.median(values)) if enough else np.nan
            rows.append({"scene_id": scene_id, "date": date, "sensor": sensor_of(scene_id),
                         "place": place, "lst_c": lst, "water_reference_c": water_c,
                         "relative_heat_c": lst - water_c, "pixels": total,
                         "observed_share": values.size / total if total else np.nan})
    return pd.DataFrame(rows)


def bootstrap_median(values, samples, rng):
    """95% interval of the median, from resampling scenes."""
    values = np.asarray(values, float)
    values = values[np.isfinite(values)]
    if values.size < 2:
        return np.nan, np.nan
    draws = np.median(rng.choice(values, (samples, values.size), replace=True), axis=1)
    low, high = np.percentile(draws, [2.5, 97.5])
    return float(low), float(high)


def summarise(scenes, settings, rng):
    """Median over scenes, per place, with a bootstrap interval."""
    rows = []
    for place, group in scenes.groupby("place", sort=False):
        low, high = bootstrap_median(group["lst_c"], settings["bootstrap_samples"], rng)
        rows.append({"place": place, "lst_median_c": median_or_nan(group["lst_c"].to_numpy()),
                     "ci_low_c": low, "ci_high_c": high,
                     "relative_heat_c": median_or_nan(group["relative_heat_c"].to_numpy()),
                     "n_scenes": int(group["lst_c"].notna().sum()),
                     "n_pixels": int(group["pixels"].iloc[0])})
    return pd.DataFrame(rows)


def class_summary(area, season, epoch, stack, class_map, settings, rng):
    masks = class_masks(class_map, settings["class_core_erosion_px"])
    expect = {name: int(name == "water") for name in masks}
    scenes = scene_table(stack, masks, open_water(class_map, settings), settings, expect)
    table = summarise(scenes, settings, rng).rename(columns={"place": "class"})
    table.insert(0, "epoch", epoch)
    table.insert(0, "season", season)
    table.insert(0, "area", area)
    return table, scenes.assign(area=area, season=season, epoch=epoch)


def transition_change(area, season, scenes, settings, rng):
    """Before and after of each transition, and the change beyond stable land.

    change_vs_stable_land_c = (after - before of the group) - (after - before of
    stable land). Subtracting stable land removes most of what differs between the
    two epochs for every place alike: sensors (Landsat 5 against 8/9), weather, dates.
    """
    wide = {k: s.pivot_table(index="scene_id", columns="place", values=value)
            for k, s in scenes.items() for value in ["lst_c"]}
    relative = {k: s.pivot_table(index="scene_id", columns="place", values="relative_heat_c")
                for k, s in scenes.items()}
    samples = settings["bootstrap_samples"]
    rows = []
    for group in TRANSITIONS:
        if any(group not in wide[k] for k in wide):
            continue
        before = wide["before"][group].to_numpy()
        after = wide["after"][group].to_numpy()
        base_b = wide["before"]["stable_land"].to_numpy()
        base_a = wide["after"]["stable_land"].to_numpy()
        changes, beyond = [], []
        for _ in range(samples):
            pick_b = rng.integers(0, len(before), len(before))
            pick_a = rng.integers(0, len(after), len(after))
            step = np.nanmedian(after[pick_a]) - np.nanmedian(before[pick_b])
            stable = np.nanmedian(base_a[pick_a]) - np.nanmedian(base_b[pick_b])
            changes.append(step)
            beyond.append(step - stable)
        b, a = median_or_nan(before), median_or_nan(after)
        stable = median_or_nan(base_a) - median_or_nan(base_b)
        rb = median_or_nan(relative["before"][group].to_numpy())
        ra = median_or_nan(relative["after"][group].to_numpy())
        pixels = scenes["after"].loc[scenes["after"]["place"] == group, "pixels"]
        with np.errstate(all="ignore"):
            low, high = np.nanpercentile(changes, [2.5, 97.5])
            beyond_low, beyond_high = np.nanpercentile(beyond, [2.5, 97.5])
        rows.append({"area": area, "season": season, "group": group,
                     "before_lst_c": b, "after_lst_c": a, "change_c": a - b,
                     "change_ci_low_c": low, "change_ci_high_c": high,
                     "change_vs_stable_land_c": (a - b) - stable,
                     "vs_stable_ci_low_c": beyond_low, "vs_stable_ci_high_c": beyond_high,
                     "before_relative_heat_c": rb, "after_relative_heat_c": ra,
                     "relative_heat_change_c": ra - rb,
                     "n_pixels": int(pixels.iloc[0]) if len(pixels) else 0,
                     "n_scenes_before": int(np.isfinite(before).sum()),
                     "n_scenes_after": int(np.isfinite(after).sum())})
    return pd.DataFrame(rows)


def transitions_for(area, season, stacks, maps, settings, rng):
    masks = transition_masks(maps["before"], maps["after"], settings["class_core_erosion_px"])
    expect = {"before": {g: int(g != "stable_land") for g in masks},
              "after": {g: int(g == "stable_water") for g in masks}}
    scenes = {k: scene_table(stacks[k], masks, open_water(maps[k], settings), settings,
                             expect[k]) for k in ("before", "after")}
    return transition_change(area, season, scenes, settings, rng)


# ---------------------------------------------------------------- maps

def median_maps(stack, class_map, settings):
    """Median surface temperature and relative heat per pixel (degrees C)."""
    celsius = stack.temperature - KELVIN
    reference = open_water(class_map, settings)
    relative = np.full_like(celsius, np.nan)
    for i in range(len(stack.ids)):
        sea = reference & (stack.water[i] == 1) & np.isfinite(celsius[i])
        if sea.sum() >= settings["min_water_reference_px"]:
            relative[i] = celsius[i] - np.median(celsius[i][sea])
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return {"lst_c": np.nanmedian(celsius, axis=0).astype(np.float32),
                    "relative_c": np.nanmedian(relative, axis=0).astype(np.float32),
                    "n_obs": np.isfinite(celsius).sum(axis=0).astype(np.int16)}


def save_map(recorder, name, grid, config, extra_inputs=(), **arrays):
    path = recorder.path("maps", name)
    np.savez_compressed(path, **arrays, bounds_utm=np.array(grid.bounds),
                        bounds_lonlat=np.array(lonlat_bbox(config)), crs=np.array(grid.crs),
                        resolution_m=np.array(grid.resolution))
    return recorder.done(path, extra_inputs)


# ---------------------------------------------------------------- yearly series

def yearly(archive, season, masks, maps_after, settings):
    """Per year: median of scene medians for water, older land and reclaimed land."""
    log = archive.log[archive.log["used"].astype(bool) & (archive.log["sensor"] == "landsat")]
    years = sorted(log["date"].str[:4].astype(int).unique())
    rows, year_maps, kept = [], [], []
    reference = open_water(maps_after, settings)
    for year in years:
        stack = archive.stack("landsat", (year, year))
        if stack is None:
            continue
        scenes = scene_table(stack, masks, reference, settings,
                             {"water": 1, "older land": 0, "reclaimed land": None})
        for place, group in scenes.groupby("place", sort=False):
            rows.append({"season": season, "year": year, "place": place,
                         "lst_median_c": median_or_nan(group["lst_c"].to_numpy()),
                         "relative_heat_c": median_or_nan(group["relative_heat_c"].to_numpy()),
                         "n_scenes": int(group["lst_c"].notna().sum()),
                         "sensors": sensors_text(stack.ids)})
        found = median_maps(stack, maps_after, settings)
        year_maps.append(found["lst_c"])
        kept.append(year)
    return pd.DataFrame(rows), np.array(kept), (np.stack(year_maps) if year_maps else None)


# ---------------------------------------------------------------- figures

def maps_figure(config, epochs, layers, stacks, windows):
    seasons = [s for s in SEASONS if all((s, k) in layers for k in epochs)]
    fig, axes = plt.subplots(len(seasons), 3, figsize=(15, 5 * len(seasons)), squeeze=False)
    resolution = config["satellite"]["landsat"]["resolution_m"]
    for row, season in enumerate(seasons):
        low, high = config["thermal"]["temperature_limits_c"][season]
        for column, key in enumerate(epochs):
            ax = axes[row, column]
            values = layers[(season, key)]["lst_c"]
            shown = ax.imshow(values, cmap="magma", vmin=low, vmax=high, interpolation="nearest")
            ids = stacks[(season, key)].ids
            years = windows[(season, key)]
            ax.set_title(f"{SEASONS[season]}, {key} {years[0]}–{years[1]}\n"
                         f"{len(ids)} scenes: {sensors_text(ids)}", fontsize=9)
            ax.axis("off")
            scale_bar(ax, resolution, values.shape[0])
            fig.colorbar(shown, ax=ax, shrink=0.75, label="surface temperature (°C)")
        ax = axes[row, 2]
        difference = layers[(season, "after")]["relative_c"] - layers[(season, "before")]["relative_c"]
        limit = max(float(np.nanpercentile(np.abs(difference), 98)), 1.0) if np.isfinite(difference).any() else 1.0
        shown = ax.imshow(difference, cmap="PuOr_r", vmin=-limit, vmax=limit, interpolation="nearest")
        ax.set_title(f"{SEASONS[season]}: change in relative heat\n(after minus before, "
                     "each relative to open water)", fontsize=9)
        ax.axis("off")
        scale_bar(ax, resolution, difference.shape[0])
        fig.colorbar(shown, ax=ax, shrink=0.75, label="°C, warmer (orange) / cooler (purple)")
    fig.suptitle(f"{config['aoi']['name']}: {TITLE}\nmedian of scenes; north up; "
                 f"{config['crs']}", fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    return fig


def class_figure(table, epochs):
    study = table[table["area"] == "study"]
    seasons = [s for s in SEASONS if (study["season"] == s).any()]
    fig, axes = plt.subplots(1, len(seasons), figsize=(6 * len(seasons), 4.5), squeeze=False)
    names = list(CLASS_KEYS.values())
    for ax, season in zip(axes[0], seasons):
        for shift, key in [(-0.12, "before"), (0.12, "after")]:
            part = study[(study["season"] == season) & (study["epoch"] == key)].set_index("class")
            part = part.reindex(names)
            x = np.arange(len(names)) + shift
            error = np.vstack([part["lst_median_c"] - part["ci_low_c"],
                               part["ci_high_c"] - part["lst_median_c"]])
            ax.errorbar(x, part["lst_median_c"], yerr=np.nan_to_num(error), fmt="o",
                        color=EPOCH_COLOURS[key], capsize=3,
                        label=f"{key} {epochs[key][0]}–{epochs[key][1]}")
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels([n.replace("_", " ") for n in names])
        ax.set_ylabel("surface temperature (°C), median of scenes")
        ax.set_title(SEASONS[season], fontsize=10)
        ax.grid(axis="y", color="#e1e0d9", linewidth=0.6)
        ax.spines[["top", "right"]].set_visible(False)
        ax.legend(frameon=False, fontsize=8)
    fig.suptitle(f"Bahrain Bay study area: {TITLE}, by land class "
                 "(bars: 95% interval over scenes)", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return fig


def transition_figure(table):
    study = table[table["area"] == "study"]
    seasons = [s for s in SEASONS if (study["season"] == s).any()]
    fig, axes = plt.subplots(1, len(seasons), figsize=(6 * len(seasons), 4.5), squeeze=False)
    for ax, season in zip(axes[0], seasons):
        part = study[study["season"] == season]
        x = np.arange(len(part))
        error = np.vstack([part["change_vs_stable_land_c"] - part["vs_stable_ci_low_c"],
                           part["vs_stable_ci_high_c"] - part["change_vs_stable_land_c"]])
        ax.bar(x, part["change_vs_stable_land_c"], color="#cc79a7", yerr=np.nan_to_num(error),
               capsize=3)
        ax.axhline(0, color="black", linewidth=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels([g.replace("_", " ") for g in part["group"]], rotation=20, ha="right")
        ax.set_ylabel("change since before epoch, beyond stable land (°C)")
        ax.set_title(SEASONS[season], fontsize=10)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle(f"Bahrain Bay: {TITLE}\nhow each kind of change warmed or cooled the surface "
                 "(95% interval over scenes)", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    return fig


def yearly_figure(table, epochs):
    seasons = [s for s in SEASONS if (table["season"] == s).any()]
    fig, axes = plt.subplots(len(seasons), 1, figsize=(11, 3.8 * len(seasons)), squeeze=False,
                             sharex=True)
    for ax, season in zip(axes[:, 0], seasons):
        part = table[table["season"] == season]
        for place, colour in PLACE_COLOURS.items():
            line = part[part["place"] == place].set_index("year")
            if line.empty:
                continue
            full = line.reindex(range(int(part["year"].min()), int(part["year"].max()) + 1))
            ax.plot(full.index, full["lst_median_c"], "-o", color=colour, markersize=4,
                    label=place)
        for key, years in epochs.items():
            ax.axvspan(years[0] - 0.4, years[1] + 0.4, color="#52514e", alpha=0.08)
            ax.text(np.mean(years), 1.01, key, transform=ax.get_xaxis_transform(),
                    ha="center", fontsize=8)
        ax.axvline(2013, color="#52514e", linestyle=":", linewidth=1)
        ax.text(2013.2, 0.03, "Landsat 8 starts", transform=ax.get_xaxis_transform(), fontsize=7)
        ax.set_ylabel(f"{SEASONS[season]}\nsurface temperature (°C)", fontsize=9)
        ax.grid(color="#e1e0d9", linewidth=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0, 0].legend(frameon=False, fontsize=8, ncol=3)
    axes[-1, 0].set_xlabel("Year (Landsat 4/5/7/8/9; places defined by the two epochs; "
                           "line breaks = no usable scene)")
    fig.suptitle(f"Bahrain Bay: {TITLE}, yearly median of scene medians", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    return fig


# ---------------------------------------------------------------- text

def summary_text(config, epochs, classes, transitions, december, controls, version, scenes_used):
    study = classes[classes["area"] == "study"]
    lines = ["# Land surface temperature (Landsat)", "",
             f"- Code version: {version}",
             f"- Epochs (approved): before {epochs['before']}, after {epochs['after']}",
             f"- Scenes used: {scenes_used}",
             f"- December scenes: {december}",
             f"- Primary land-class method: {config['analysis']['primary_method']}",
             f"- Control area: {config['control_aoi'] or 'not chosen yet: all candidates shown'}",
             "",
             "**This is the temperature of the surface (ground, roofs, water) at about 10:30 "
             "local time, not the air temperature and not human comfort.** Comfort also "
             "depends on air temperature, humidity, wind and shade.", "",
             "## By land class (study area)", "",
             markdown_table(study[["season", "epoch", "class", "lst_median_c", "ci_low_c",
                                   "ci_high_c", "relative_heat_c", "n_scenes", "n_pixels"]]), "",
             "relative_heat_c = surface temperature minus open water in the same scene. "
             f"Empty values: not measured (fewer than {config['thermal']['min_place_px']} core "
             "pixels, about two thermal pixels).", "",
             "## By kind of change (study area)", "",
             markdown_table(transitions[transitions["area"] == "study"][
                 ["season", "group", "before_lst_c", "after_lst_c", "change_c",
                  "change_vs_stable_land_c", "vs_stable_ci_low_c", "vs_stable_ci_high_c",
                  "relative_heat_change_c", "n_pixels"]]), "",
             "change_vs_stable_land_c is the change of a place minus the change of land that "
             "stayed land. That removes most of the sensor and weather difference between "
             "the two epochs. A place that was water before and is land now compares sea "
             "surface (before) with land surface (after).", ""]
    if controls is not None and not controls.empty:
        lines += ["## Control coasts (August to October)", "",
                  "Stable land and stable water should change about the same in a control "
                  "coast as in the study area if the change is due to sensors and weather.", "",
                  markdown_table(controls[["area", "group", "before_lst_c", "after_lst_c",
                                           "change_c", "n_pixels"]]), ""]
    lines += ["## Limits", "",
              "- Before is Landsat 5 TM (120 m thermal band), after is mostly Landsat 8/9 TIRS "
              "(100 m). Their surface temperatures are not exactly comparable: use relative "
              "heat and the change beyond stable land, not the raw difference.",
              "- Thermal pixels are 100 to 120 m wide, resampled to 30 m by the provider. "
              "Small patches (a park, a single roof) are blurred with their surroundings.",
              "- One overpass time (about 10:30 local). Afternoon and night are not measured.",
              "- December pixels use the August to October land class of the same epoch.",
              "- Land classes are not yet checked against human labels; built-up and bare "
              "are often confused (see change_summary.md).",
              "- The CanSat does not measure surface temperature and cannot check these "
              "values.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- stage

def run_thermal(config, refresh=False):
    """T1 thermal layers, then the coast what-if model (twin.coast)."""
    from .analysis import train

    settings = config["thermal"]
    epochs = epochs_from_config(config)
    archive = Archive.from_disk(config)
    method = config["analysis"]["primary_method"]
    model = train(archive)[0] if method == "forest" else None
    grid = make_grid(config, "landsat")
    rng = np.random.default_rng(settings["seed"])

    stacks, water, maps = class_maps(archive, epochs, model, config)
    seasons = {("aug_oct", k): stacks[k] for k in epochs}
    december, december_log, failures = december_archive(config, refresh)
    for key, years in december_epochs(config, epochs).items():
        found = december.stack("landsat", years)
        if found is not None:
            seasons[("december", key)] = found

    used = [i for s in seasons.values() for i in s.ids]
    folder = cache_folder(config)
    inputs = [folder / "search.json", folder / settings["december_search_file"],
              config["paths"]["tables"] / "satellite" / "scene_log.csv",
              *archive.paths([i for s in stacks.values() for i in s.ids]),
              *december.paths([s for (season, _), st in seasons.items() if season == "december"
                               for s in st.ids])]
    recorder = Recorder(config, inputs, {"thermal": settings, "analysis": config["analysis"],
                                         "satellite_months": config["satellite"]["months"]})
    recorder.table(december_log, "tables", "satellite", "scene_log_december.csv")

    class_rows, scene_rows, transition_rows, layers = [], [], [], {}
    for (season, key), stack in seasons.items():
        table, scenes = class_summary("study", season, key, stack, maps[key], settings, rng)
        class_rows.append(table)
        scene_rows.append(scenes)
        layers[(season, key)] = median_maps(stack, maps[key], settings)
        save_map(recorder, f"thermal_{season}_{key}.npz", grid, config,
                 classes=maps[key], scene_ids=np.array(stack.ids), **layers[(season, key)])
    for season in SEASONS:
        if all((season, k) in seasons for k in epochs):
            transition_rows.append(transitions_for(
                "study", season, {k: seasons[(season, k)] for k in epochs}, maps, settings, rng))

    yearly_rows = []
    masks = place_masks(maps["before"], maps["after"], settings["class_core_erosion_px"])
    for season, source in [("aug_oct", archive), ("december", december)]:
        table, years, cube = yearly(source, season, masks, maps["after"], settings)
        yearly_rows.append(table)
        if cube is not None:
            save_map(recorder, f"thermal_yearly_{season}.npz", grid, config,
                     years=years, lst_c=cube.astype(np.float32))

    control_rows = []
    for candidate in config["control_candidates"]:
        print(f"thermal control candidate: {candidate['name']}", flush=True)
        local = control_archive(config, candidate, epochs, refresh)
        c_stacks, _, c_maps = class_maps(local, epochs, model, local.config)
        name = candidate["name"]
        for key in epochs:
            table, scenes = class_summary(name, "aug_oct", key, c_stacks[key], c_maps[key],
                                          settings, rng)
            class_rows.append(table)
        control_rows.append(transitions_for(name, "aug_oct", c_stacks, c_maps, settings, rng)
                            .assign(chosen=name == config["control_aoi"]))

    classes = pd.concat(class_rows, ignore_index=True)[SUMMARY_COLUMNS]
    transitions = pd.concat(transition_rows + control_rows, ignore_index=True)
    controls = (pd.concat(control_rows, ignore_index=True)
                if control_rows else pd.DataFrame())
    recorder.table(classes, "tables", "satellite", "thermal_class_summary.csv")
    recorder.table(transitions, "tables", "satellite", "thermal_transitions.csv")
    recorder.table(pd.concat(yearly_rows, ignore_index=True), "tables", "satellite",
                   "thermal_yearly.csv")
    recorder.table(pd.concat(scene_rows, ignore_index=True), "tables", "satellite",
                   "thermal_scenes.csv")

    windows = {**{("aug_oct", k): y for k, y in epochs.items()},
               **{("december", k): y for k, y in december_epochs(config, epochs).items()}}
    recorder.figure(maps_figure(config, epochs, layers, seasons, windows),
                    "figures", "satellite", "thermal_maps.png")
    recorder.figure(class_figure(classes, epochs), "figures", "satellite", "thermal_by_class.png")
    recorder.figure(transition_figure(transitions), "figures", "satellite",
                    "thermal_transitions.png")
    recorder.figure(yearly_figure(pd.concat(yearly_rows, ignore_index=True), epochs),
                    "figures", "satellite", "thermal_yearly.png")
    dec_text = (f"{len(december_log)} found, {int(december_log['used'].sum())} accepted, "
                f"{len(failures)} download failures; December windows "
                f"{december_epochs(config, epochs)}; scenes in them: "
                + ", ".join(f"{k} {len(seasons[('december', k)].ids) if ('december', k) in seasons else 0}"
                            for k in epochs))
    recorder.text(summary_text(config, epochs, classes, transitions, dec_text,
                               controls.drop(columns="chosen") if not controls.empty else None,
                               recorder.version,
                               {f"{s} {k}": len(st.ids) for (s, k), st in seasons.items()}),
                  "tables", "satellite", "thermal_summary.md")

    written = list(recorder.written)
    if config["twin"]["coast"]["enabled"]:
        from ..twin.coast import run_coast
        context = {"archive": archive, "epochs": epochs, "stacks": stacks, "water": water,
                   "maps": maps, "grid": grid, "transitions": transitions,
                   "inputs": inputs}
        written += run_coast(config, context)
    return written
