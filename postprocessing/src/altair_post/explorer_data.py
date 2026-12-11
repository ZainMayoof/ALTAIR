"""Files for the map explorer (outputs/dashboard/explorer/ and a few beside it).

The explorer (postprocessing/explorer/) is a static web page that only reads
files. Everything it shows is computed here or earlier in the pipeline; nothing
is invented. A result we do not have is written as null with a reason.

The agreement between this file and the app is src/altair_post/contracts.py. In short:
- grid.json     where the 30 m Landsat grid sits on the Earth
- layers.json   one entry per map picture (PNG), with its legend and caveat
- pixels.json   the history of every pixel, for the note shown when you click
- whatif.json   per-pixel modelled change of surface temperature if land changed use
- findings.json one line per main result, with its status and evidence file
"""

import base64
import json
import math
import shutil

import numpy as np
import pandas as pd
from matplotlib import colormaps
from PIL import Image
from rasterio.warp import transform_bounds

from .satellite.classify import BARE, BUILT, CLASSES, COLOURS, VEGETATION, WATER, indices
from .satellite.preprocess import REFLECTIVE
from .drop_history import write_drop_history
from .satellite.grid import make_grid

FOLDER = "explorer"
NOT_MEASURED_I16 = -32768
# Transition codes in pixels.json (contracts.py)
TRANSITIONS = {1: "stable water", 2: "stable land", 3: "water to built-up",
               4: "water to bare/reclaimed", 5: "water to vegetation", 6: "land to water"}
TRANSITION_COLOURS = {1: "#0072b2", 2: "#d9d9d9", 3: "#d55e00", 4: "#e69f00", 5: "#009e73",
                      6: "#56b4e9"}
CLASS_KEY = {WATER: "water", BUILT: "built_up", BARE: "bare_reclaimed", VEGETATION: "vegetation"}
# Heat map colours are set in config.yaml heat_colours (light yellow = cooler, dark red = hotter).
STEPS = 64               # colours in a continuous palette PNG


# ---------------------------------------------------------------- small helpers

def b64(array):
    """Base64 of a little-endian typed array, row-major (as the contract says)."""
    array = np.ascontiguousarray(array)
    if array.dtype.byteorder == ">":
        array = array.byteswap().newbyteorder()
    return base64.b64encode(array.tobytes()).decode("ascii")


def centi(values):
    """Degrees C as int16 hundredths; NaN becomes the 'not measured' value."""
    out = np.full(values.shape, NOT_MEASURED_I16, np.int16)
    good = np.isfinite(values)
    out[good] = np.clip(np.round(values[good] * 100), -32767, 32767).astype(np.int16)
    return out


def hex_colours(name, count=9):
    cmap = colormaps[name]
    return ["#%02x%02x%02x" % tuple(round(255 * c) for c in cmap(i / (count - 1))[:3])
            for i in range(count)]


def lonlat_bounds(grid):
    west, south, east, north = transform_bounds(grid.crs, "EPSG:4326", *grid.bounds)
    return [round(west, 6), round(south, 6), round(east, 6), round(north, 6)]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def number(value):
    """A float, or None for anything missing (never zero)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ---------------------------------------------------------------- PNG writers

def categorical_png(path, values, colours):
    """Palette PNG: index 0 is transparent (no data), index n uses colours[n]."""
    palette = [0, 0, 0]
    for index in range(1, 256):
        colour = colours.get(index, "#000000").lstrip("#")
        palette += [int(colour[i:i + 2], 16) for i in (0, 2, 4)]
    image = Image.fromarray(values.astype(np.uint8), mode="P")
    image.putpalette(palette)
    image.save(path, transparency=0, optimize=True)


def continuous_png(path, values, low, high, cmap_name):
    """Palette PNG of STEPS colours between low and high; NaN is transparent.

    Values outside the range take the end colours: the picture is clipped, the
    data in pixels.json is not.
    """
    cmap = colormaps[cmap_name]
    scaled = np.clip((values - low) / (high - low), 0, 1)
    index = np.where(np.isfinite(values), 1 + np.round(np.nan_to_num(scaled) * (STEPS - 1)), 0)
    palette = [0, 0, 0]
    for i in range(STEPS):
        palette += [round(255 * c) for c in cmap(i / (STEPS - 1))[:3]]
    palette += [0, 0, 0] * (256 - 1 - STEPS)
    image = Image.fromarray(index.astype(np.uint8), mode="P")
    image.putpalette(palette)
    image.save(path, transparency=0, optimize=True)


def rgb_png(path, composite, maximum):
    """True colour from a (6, rows, cols) reflectance composite (blue, green, red first)."""
    rgb = np.dstack([composite[2], composite[1], composite[0]]) / maximum
    seen = np.isfinite(rgb).all(axis=2)
    pixels = (np.clip(np.nan_to_num(rgb), 0, 1) * 255).astype(np.uint8)
    alpha = np.where(seen, 255, 0).astype(np.uint8)
    Image.fromarray(np.dstack([pixels, alpha]), mode="RGBA").save(path, optimize=True)


# ---------------------------------------------------------------- the writer

class Layers:
    """Collects layers.json entries while writing their PNGs."""

    def __init__(self, out, grid):
        self.out, self.grid, self.entries = out, grid, []
        self.bounds = lonlat_bounds(grid)

    def add(self, layer_id, mode, group, title, legend, source, writer, *, year=None,
            epoch=None, season=None, caveat=None, reliable=True, bounds=None, extra=None):
        name = f"{FOLDER}/layers/{layer_id}.png"
        writer(self.out.path(name))
        self.entries.append({"id": layer_id, "mode": mode, "group": group, "title": title,
                             "year": year, "epoch": epoch, "season": season, "png": name,
                             "bounds_lonlat": bounds or self.bounds, "legend": legend,
                             "source": source, "caveat": caveat, "reliable": bool(reliable),
                             **(extra or {})})


def class_legend():
    return {"type": "categorical", "items": [
        {"value": v, "label": CLASSES[v], "colour": COLOURS[v]} for v in CLASSES]}


def continuous_legend(low, high, unit, cmap_name):
    return {"type": "continuous", "min": low, "max": high, "unit": unit,
            "colours": hex_colours(cmap_name)}


def transitions_map(before, after):
    """Contract codes 0 to 6 from the before and after class maps."""
    out = np.zeros(before.shape, np.uint8)
    seen = (before > 0) & (after > 0)
    land_before = np.isin(before, [BUILT, BARE, VEGETATION])
    land_after = np.isin(after, [BUILT, BARE, VEGETATION])
    out[seen & (before == WATER) & (after == WATER)] = 1
    out[seen & land_before & land_after] = 2
    out[seen & (before == WATER) & (after == BUILT)] = 3
    out[seen & (before == WATER) & (after == BARE)] = 4
    out[seen & (before == WATER) & (after == VEGETATION)] = 5
    out[seen & land_before & (after == WATER)] = 6
    return out


def load_maps(config, summary):
    """Every map the explorer needs that exists on disk (missing ones are left out)."""
    maps = config["paths"]["maps"]
    primary = summary["primary_method"]
    found = {}
    for key in ("before", "after"):
        classes = maps / f"classes_{primary}_{key}.npz"
        composite = maps / f"composite_{key}.npz"
        if classes.exists():
            found[f"classes_{key}"] = np.load(classes)["classes"]
        if composite.exists():
            data = np.load(composite)
            found[f"composite_{key}"] = data["composite"]
            found[f"occurrence_{key}"] = data["occurrence"]
        for season in ("aug_oct", "december"):
            path = maps / f"thermal_{season}_{key}.npz"
            if path.exists():
                data = np.load(path)
                found[f"lst_{season}_{key}"] = data["lst_c"]
                found[f"relative_{season}_{key}"] = data["relative_c"]
                found[f"scenes_{season}_{key}"] = len(data["scene_ids"])
    yearly = maps / "projection_yearly_classes.npz"
    if yearly.exists():
        data = np.load(yearly)
        found["years"] = [int(y) for y in data["years"]]
        found["year_scenes"] = [int(s) for s in data["scenes"]]
        found["year_classes"] = data["classes"]
        found["reclaimed"] = data["reclaimed"]
    heat_years = maps / "thermal_yearly_aug_oct.npz"
    if heat_years.exists():
        data = np.load(heat_years)
        found["heat_years"] = [int(y) for y in data["years"]]
        found["heat_yearly"] = data["lst_c"]
    return found


PRIORITY_COLOURS = {1: "#d55e00", 2: "#0072b2"}


def priority_map(reclaimed, relative):
    """1 = reclaimed and in the hottest third, 2 = reclaimed and in the coolest third, 0 = neither.

    Thirds are taken over reclaimed pixels with a relative-heat value, recent epoch, Aug to Oct.
    One indicator only: no combined score. Returns (map, details) or (None, reason).
    """
    if reclaimed.shape != relative.shape:
        return None, "reclaimed and heat maps are on different grids"
    inside = reclaimed.astype(bool) & np.isfinite(relative)
    if inside.sum() < 3:
        return None, "fewer than 3 reclaimed pixels with a heat value"
    cool, hot = np.percentile(relative[inside], [100 / 3, 200 / 3])
    found = np.zeros(relative.shape, np.uint8)
    found[inside & (relative >= hot)] = 1
    found[inside & (relative <= cool)] = 2
    details = {"indicator": "relative heat (surface °C above open water), Aug-Oct, recent epoch",
               "pixels_reclaimed_with_value": int(inside.sum()),
               "threshold_coolest_third_c": float(cool), "threshold_hottest_third_c": float(hot),
               "pixels_look_here_first": int((found == 1).sum()),
               "pixels_benchmark": int((found == 2).sum()),
               "pixels_neither": int(inside.sum() - (found > 0).sum())}
    return found, details


def index_by_third(found, maps):
    """Median of each spectral index (recent epoch) on the hottest and the coolest third of
    reclaimed land: what the surface is like where it is hot and where it is cool."""
    out = {}
    for name in INDEX_NAMES:
        values = maps.get(f"index_{name}_after")
        if values is None:
            continue
        out[name] = {}
        for code, part in ((1, "hottest"), (2, "coolest")):
            inside = values[(found == code) & np.isfinite(values)]
            out[name][part] = float(np.median(inside)) if inside.size else None
    return out


def priority_layer(out, layers, maps, label):
    if "reclaimed" not in maps or "relative_aug_oct_after" not in maps:
        return
    found, details = priority_map(maps["reclaimed"], maps["relative_aug_oct_after"])
    if found is None:
        return
    layers.add("priority_aug_oct_after", "heat", "priority", f"Reclaimed land: where to look first, Aug–Oct {label['after']}",
               {"type": "categorical", "items": [
                   {"value": 1, "label": "look here first (hottest third of reclaimed land)", "colour": PRIORITY_COLOURS[1]},
                   {"value": 2, "label": "benchmark (coolest third of reclaimed land)", "colour": PRIORITY_COLOURS[2]}]},
               "Landsat relative heat on reclaimed pixels, thirds by percentile",
               lambda p: categorical_png(p, found, PRIORITY_COLOURS), epoch="after", season="aug_oct",
               caveat="One indicator only, surface heat; not a combined score and not a plan.",
               extra={"index_by_third": index_by_third(found, maps)})
    out.json(f"{FOLDER}/layers/priority_aug_oct_after.meta.json", details)


INDEX_NAMES = {"ndvi": "NDVI", "ndwi": "NDWI", "mndwi": "MNDWI", "ndbi": "NDBI", "vari": "VARI"}


def index_layers(layers, config, summary, maps, label):
    """The five spectral indices of each period's Landsat median composite, as maps.

    Display only: the classification still uses its own approved features. Each layer also
    carries the median index per land class of that period (Landsat classes, same pixels).
    """
    settings = config.get("index_maps")
    if not settings:
        return
    for key in ("before", "after"):
        if f"composite_{key}" not in maps:
            continue
        bands = dict(zip(REFLECTIVE, maps[f"composite_{key}"]))
        values = indices(bands, config["analysis"]["vari_min_denominator"])
        dark = (bands["nir"] + bands["swir1"]) < config["index_ndbi_min_nir_swir1"]
        values["ndbi"] = np.where(dark, np.nan, values["ndbi"])
        classes = maps.get(f"classes_{key}")
        for name, (low, high, cmap) in settings.items():
            index = values[name]
            maps[f"index_{name}_{key}"] = index
            by_class = {}
            if classes is not None:
                for code, class_name in CLASSES.items():
                    inside = index[(classes == code) & np.isfinite(index)]
                    by_class[class_name] = float(np.median(inside)) if inside.size else None
            layers.add(f"index_{name}_{key}", "then_now", "index", f"{INDEX_NAMES[name]} {label[key]}",
                       continuous_legend(low, high, INDEX_NAMES[name], cmap),
                       f"Landsat median of {len(summary['scene_dates'][key])} Aug–Oct scenes",
                       lambda p, v=index, lo=low, hi=high, c=cmap: continuous_png(p, v, lo, hi, c),
                       epoch=key, extra={"index": name, "median_by_class": by_class})


def write_layers(out, config, summary, maps, grid):
    layers = Layers(out, grid)
    epochs = summary["epochs"]
    label = {k: f"{v[0]}–{v[1]}" for k, v in epochs.items()}
    minimum = config["analysis"]["min_scenes_per_year"]
    maximum = config["satellite"]["quicklook_max_reflectance"]
    classes_note = ("Built-up and bare are often confused; trust developed land "
                    "(the two together) more than the split.")

    for key in ("before", "after"):
        if f"composite_{key}" in maps:
            layers.add(f"true_colour_{key}", "then_now", "true_colour",
                       f"Landsat {label[key]}", None,
                       f"Landsat median of {len(summary['scene_dates'][key])} Aug–Oct scenes",
                       lambda p, k=key: rgb_png(p, maps[f"composite_{k}"], maximum), epoch=key)
        if f"classes_{key}" in maps:
            layers.add(f"classes_{key}", "then_now", "classes", f"Land cover {label[key]}",
                       class_legend(), f"Landsat, {summary['primary_method']} method",
                       lambda p, k=key: categorical_png(p, maps[f"classes_{k}"], COLOURS),
                       epoch=key, caveat=classes_note)
        if f"occurrence_{key}" in maps:
            layers.add(f"water_{key}", "then_now", "water", f"How often water {label[key]}",
                       continuous_legend(0, 1, "share of scenes", "Blues"),
                       "Landsat MNDWI, per-scene threshold",
                       lambda p, k=key: continuous_png(p, maps[f"occurrence_{k}"], 0, 1, "Blues"),
                       epoch=key, caveat="Tide moves the waterline on the flats.")

    index_layers(layers, config, summary, maps, label)

    for year, scenes, classes in zip(maps.get("years", []), maps.get("year_scenes", []),
                                     maps.get("year_classes", [])):
        enough = scenes >= minimum
        layers.add(f"classes_{year}", "then_now", "classes", f"Land cover {year}", class_legend(),
                   f"Landsat, {scenes} Aug–Oct scene{'s' if scenes != 1 else ''}",
                   lambda p, c=classes: categorical_png(p, c, COLOURS), year=year,
                   caveat=None if enough else f"Only {scenes} scene(s): tide and haze not averaged out.",
                   reliable=enough)

    if "classes_before" in maps and "classes_after" in maps:
        change = transitions_map(maps["classes_before"], maps["classes_after"])
        layers.add("change", "then_now", "change", f"What changed {label['before']} → {label['after']}",
                   {"type": "categorical", "items": [
                       {"value": v, "label": TRANSITIONS[v], "colour": TRANSITION_COLOURS[v]}
                       for v in TRANSITIONS]},
                   "Landsat class maps of the two periods",
                   lambda p: categorical_png(p, change, TRANSITION_COLOURS), caveat=classes_note)

    if "reclaimed" in maps:
        mask = maps["reclaimed"].astype(np.uint8)
        layers.add("reclaimed", "what_if", "reclaimed", "Reclaimed land",
                   {"type": "categorical", "items": [{"value": 1, "label": "sea in "
                                                      f"{label['before']}, land in {label['after']}",
                                                      "colour": "#cc79a7"}]},
                   "Landsat water maps of the two periods",
                   lambda p: categorical_png(p, mask, {1: "#cc79a7"}))

    limits = config["thermal"]["temperature_limits_c"]
    colours = config["heat_colours"]
    rel_range = tuple(colours["relative_range_c"])
    season_name = {"aug_oct": "Aug–Oct", "december": "December"}
    for season in ("aug_oct", "december"):
        low, high = limits[season]
        for key in ("before", "after"):
            name = f"lst_{season}_{key}"
            if name not in maps:
                continue
            scenes = maps[f"scenes_{season}_{key}"]
            years = config["thermal"]["december_epochs"][key] if season == "december" else epochs[key]
            span = f"{years[0]}–{years[1]}"
            source = f"Landsat surface temperature, median of {scenes} scenes, about 10:30 local"
            caveat = ("Surface, not air. Landsat 5 before, Landsat 8/9 after."
                      + (" Few clear December scenes." if season == "december" else ""))
            layers.add(f"heat_{season}_{key}", "heat", "heat",
                       f"Surface temperature, {season_name[season]} {span}",
                       continuous_legend(low, high, "°C", colours["surface"]), source,
                       lambda p, n=name, a=low, b=high, c=colours["surface"]: continuous_png(p, maps[n], a, b, c),
                       epoch=key, season=season, caveat=caveat, reliable=scenes >= minimum)
            layers.add(f"relative_{season}_{key}", "heat", "relative_heat",
                       f"Hotter than the sea, {season_name[season]} {span}",
                       continuous_legend(*rel_range, "°C above open water", colours["relative"]), source,
                       lambda p, n=f"relative_{season}_{key}": continuous_png(p, maps[n], *rel_range,
                                                                              colours["relative"]),
                       epoch=key, season=season, caveat=caveat, reliable=scenes >= minimum)
        if f"lst_{season}_before" in maps and f"lst_{season}_after" in maps:
            difference = maps[f"lst_{season}_after"] - maps[f"lst_{season}_before"]
            layers.add(f"heat_change_{season}", "heat", "change",
                       f"Surface temperature change, {season_name[season]}",
                       continuous_legend(-15, 15, "°C, after minus before", colours["change"]),
                       "Landsat surface temperature, after period minus before period",
                       lambda p, d=difference: continuous_png(p, d, -15, 15, colours["change"]),
                       season=season,
                       caveat="Part of the change everywhere is sensor and weather: compare with land that stayed land.")

    priority_layer(out, layers, maps, label)

    low, high = limits["aug_oct"]
    SEQ = colours["surface"]
    for year, values in zip(maps.get("heat_years", []), maps.get("heat_yearly", [])):
        if not np.isfinite(values).any():
            continue
        scenes = dict(zip(maps.get("years", []), maps.get("year_scenes", []))).get(year)
        layers.add(f"heat_aug_oct_{year}", "heat", "heat", f"Surface temperature, Aug–Oct {year}",
                   continuous_legend(low, high, "°C", SEQ),
                   "Landsat surface temperature, median of the year's scenes",
                   lambda p, v=values: continuous_png(p, v, low, high, SEQ),
                   year=year, season="aug_oct", caveat="Surface, not air.",
                   reliable=scenes is not None and scenes >= minimum)
    return layers.entries


def write_pixels(out, maps, grid):
    rows, columns = grid.height, grid.width
    data = {"shape": [rows, columns], "years": maps.get("years", []),
            "scenes_per_year": maps.get("year_scenes", []),
            "classes_u8": b64(np.asarray(maps["year_classes"], np.uint8))
            if "year_classes" in maps else None,
            "lst_cK_i16": {}, "transition_u8": None, "reclaimed_u8": None,
            "transition_labels": TRANSITIONS}
    for season in ("aug_oct", "december"):
        for key in ("before", "after"):
            name = f"lst_{season}_{key}"
            data["lst_cK_i16"][f"{season}_{key}"] = b64(centi(maps[name])) if name in maps else None
    if "classes_before" in maps and "classes_after" in maps:
        data["transition_u8"] = b64(transitions_map(maps["classes_before"], maps["classes_after"]))
    if "reclaimed" in maps:
        data["reclaimed_u8"] = b64(maps["reclaimed"].astype(np.uint8))
    data["index_milli_i16"] = {}
    for name in INDEX_NAMES:
        for key in ("before", "after"):
            values = maps.get(f"index_{name}_{key}")
            if values is not None:
                milli = np.where(np.isfinite(values), np.round(np.clip(values, -1, 1) * 1000), NOT_MEASURED_I16)
                data["index_milli_i16"][f"{name}_{key}"] = b64(milli.astype("<i2"))
    out.json(f"{FOLDER}/pixels.json", data)


def write_whatif(out, config):
    path = config["paths"]["maps"] / "twin_coast_whatif.npz"
    settings = config["twin"]["coast"]
    caveats = ["Surface temperature at about 10:30, Aug–Oct; not air, not comfort.",
               "A changed pixel takes the typical values of that land use in this bay.",
               "Thermal pixels are 100 m: small patches are below what the data resolves."]
    base = {"targets": [], "delta_cK_i16": {}, "rmse_k": None, "caveats": caveats,
            "model": {"kind": settings["primary_model"], "cv_r2": None, "cv_rmse_k": None,
                      "gate": settings["min_cv_r2"], "note": settings.get("primary_choice_note")}}
    if not path.exists():
        out.json(f"{FOLDER}/whatif.json",
                 {"status": "not run: run 'python -m altair_post thermal' first", **base})
        return
    data = np.load(path)
    status = str(data["status"])
    targets = [str(t) for t in data["targets"]]
    base["model"].update({"kind": str(data["model"]), "cv_r2": number(data["cv_r2"]),
                          "cv_rmse_k": number(data["cv_rmse_k"]), "gate": number(data["gate"])})
    base["rmse_k"] = number(data["cv_rmse_k"])
    base["targets"] = targets
    base["delta_cK_i16"] = {t: b64(centi(data[f"delta_{t}"])) for t in targets}
    out.json(f"{FOLDER}/whatif.json", {"status": status, **base})


# ---------------------------------------------------------------- findings

def finding(identifier, title, value=None, unit=None, low=None, high=None, status="not measured",
            evidence=None, caveat=None):
    return {"id": identifier, "title": title, "value": number(value), "unit": unit,
            "low": number(low), "high": number(high), "status": status,
            "evidence": evidence, "caveat": caveat}


def h1_findings(tables, summary):
    primary = summary["primary_method"]
    areas = pd.read_csv(tables / "area_change.csv") if (tables / "area_change.csv").exists() else None
    rows = []
    for identifier, name, title in [("h1_water", "water", "Sea lost to land"),
                                    ("h1_developed", "built-up + bare/reclaimed",
                                     "Developed land gained")]:
        verdict = summary.get("verdicts", {}).get(primary, {}).get(name)
        if verdict is None or areas is None:
            rows.append(finding(identifier, title, caveat="not measured: run 'change' first"))
            continue
        row = areas[(areas["method"] == primary) & (areas["class"] == name)].iloc[0]
        rows.append(finding(
            identifier, title, row["change_ha"], "ha", row["bootstrap_low_ha"],
            row["bootstrap_high_ha"],
            "supported" if verdict["beyond_error"] else "not supported", "area_change.csv",
            f"{verdict['change_points']:+.1f}% of the area against an error limit of "
            f"{verdict['error_limit_points']:.1f}% ({verdict.get('basis', 'map areas')})."))
    return rows


def heat_findings(tables):
    path = tables / "thermal_transitions.csv"
    if not path.exists():
        return [finding("heat_reclaimed", "Reclaimed land hotter",
                        caveat="not measured: run 'thermal' first"),
                finding("heat_december", "December too", caveat="not measured: run 'thermal' first")]
    table = pd.read_csv(path)
    rows = []
    for identifier, season, title in [("heat_reclaimed", "aug_oct", "Former sea now hotter, Aug–Oct"),
                                      ("heat_december", "december", "Former sea now hotter, December")]:
        found = table[(table["area"] == "study") & (table["season"] == season)
                      & (table["group"] == "water_to_bare")]
        if found.empty:
            rows.append(finding(identifier, title, caveat="not measured: no such pixels"))
            continue
        row = found.iloc[0]
        low = row["vs_stable_ci_low_c"]
        status = ("not measured" if number(low) is None
                  else "supported" if low > 0 else "not supported")
        rows.append(finding(
            identifier, title, row["change_vs_stable_land_c"], "°C", low, row["vs_stable_ci_high_c"],
            status, "thermal_transitions.csv",
            f"Sea that became bare land, beyond the change of land that stayed land; "
            f"{int(row['n_scenes_before'])} and {int(row['n_scenes_after'])} scenes. Surface, not air."))
    return rows


def control_finding(tables, config):
    chosen = config.get("control_aoi")
    path = tables / "control_change.csv"
    title = "Control coast barely changed"
    if not chosen:
        return finding("control_noise", title, caveat="not measured: no control coast chosen")
    if not path.exists():
        return finding("control_noise", title, caveat="not measured: run 'change' first")
    table = pd.read_csv(path)
    primary = config["analysis"]["primary_method"]
    found = table[(table["area"] == chosen) & (table["method"] == primary)
                  & (table["class"] == "water")]
    if found.empty:
        return finding("control_noise", title,
                       caveat=f"not measured: {chosen} not yet processed by 'change'")
    row = found.iloc[0]
    if number(row["change_ha"]) is None or number(row["boundary_error_ha"]) is None:
        return finding("control_noise", title, caveat="not measured: control change or its error missing")
    quiet = abs(row["change_ha"]) <= row["boundary_error_ha"]
    return finding("control_noise", title, row["change_ha"], "ha", row["bootstrap_low_ha"],
                   row["bootstrap_high_ha"], "supported" if quiet else "not supported",
                   "control_change.csv",
                   f"Water change on {chosen}; its built/bare change includes real housing.")


def projection_findings(tables):
    path = tables / "projection_shares.csv"
    rows = []
    for identifier, area, title in [("projection_reclaimed", "reclaimed land",
                                     "Reclaimed land developed by 2036"),
                                    ("projection_all_land", "all land now",
                                     "All land developed by 2036")]:
        if not path.exists():
            rows.append(finding(identifier, title, caveat="not measured: run 'projection' first"))
            continue
        table = pd.read_csv(path)
        found = table[(table["area"] == area) & (table["scheme"] == "3 classes")
                      & (table["kind"] == "projected")
                      & table["class"].str.startswith("developed")]
        if found.empty:
            rows.append(finding(identifier, title, caveat="not measured: no projection"))
            continue
        row = found.sort_values("year").iloc[-1]
        reliable = str(row["reliable"]).strip().lower() == "reliable"
        rows.append(finding(identifier, f"{area.capitalize()} developed by {int(row['year'])}",
                            100 * row["share"], "%", 100 * row["ci_low"], 100 * row["ci_high"],
                            "supported" if reliable else "unreliable", "projection_shares.csv",
                            "Trend projection, not a forecast; knows nothing of real plans."
                            + ("" if reliable else " Failed its backtest.")))
    return rows


def vegetation_finding(tables, primary):
    path = tables / "vegetation_check.csv"
    title = "Vegetation on former sea"
    if not path.exists():
        return finding("vegetation_check", title, caveat="not measured: run 'change' first")
    table = pd.read_csv(path)
    found = table[(table["method"] == primary) & (table["place"] == "water in the before epoch")]
    if found.empty:
        return finding("vegetation_check", title, caveat="not measured")
    row = found.iloc[0]
    return finding("vegetation_check", title, row["share_of_vegetation_pct"], "% of vegetation",
                   status="unreliable", evidence="vegetation_check.csv",
                   caveat="Likely algae, seagrass or wet tidal flat; needs human labels.")


def model_finding(config):
    path = config["paths"]["tables"] / "satellite" / "twin_coast_model.csv"
    title = "Heat model skill"
    if not path.exists():
        return finding("heat_model", title, caveat="not measured: run 'thermal' first")
    table = pd.read_csv(path)
    kind = config["twin"]["coast"]["primary_model"]
    found = table[(table["model"] == kind) & table["cv_r2"].notna()]
    if found.empty:
        return finding("heat_model", title, caveat="not measured")
    row = found.iloc[0]
    gate = config["twin"]["coast"]["min_cv_r2"]
    return finding("heat_model", title, row["cv_r2"], "R² (block cross-validated)",
                   status="supported" if row["cv_r2"] >= gate else "not supported",
                   evidence="twin_coast_model.csv",
                   caveat=f"{kind} model, error {row['cv_rmse_k']:.1f} K; what-if needs R² ≥ {gate}.")


def accuracy_finding(tables, primary):
    path = tables / "accuracy.csv"
    title = "Map accuracy (human labels)"
    if not path.exists():
        return finding("accuracy", title, caveat="not measured: run 'change' first")
    table = pd.read_csv(path)
    found = table[(table["reference"] == "human labels") & (table["method"] == primary)
                  & (table["epoch"] == "after")]
    if found.empty or not (found["points"] > 0).any():
        return finding("accuracy", title, evidence="accuracy.csv",
                       caveat="not measured: validation points not labelled yet")
    row = found.iloc[0]
    return finding("accuracy", title, 100 * row["overall"], "%", status="measured",
                   evidence="accuracy.csv", caveat=f"{int(row['points'])} labelled points, after period.")


def h2_finding(config, run_id):
    title = "Drop photos resolve mixed pixels"
    if not run_id:
        return finding("h2_cansat", title, caveat="not measured: no drop yet")
    path = config["paths"]["tables"] / run_id / "purity_summary_sentinel2.csv"
    if not path.exists():
        return finding("h2_cansat", title,
                       caveat="not measured: no georeferenced drop photo inside the satellite map")
    table = pd.read_csv(path)
    pixels = table["pixels"].sum()
    if not pixels:
        return finding("h2_cansat", title, caveat="not measured: no Sentinel-2 pixel covered")
    mixed = (table["share_mixed"] * table["pixels"]).sum() / pixels
    # Mixed pixels show that mixing exists, not that Sentinel-2 misses it, so H2 itself
    # stays "not measured"; the share is given in words only.
    return finding("h2_cansat", title, evidence="comparison/purity_summary_sentinel2.csv",
                   caveat=f"not measured: {100 * mixed:.0f}% of the {int(pixels)} Sentinel-2 pixels under "
                          "the photos hold more than one surface, but whether Sentinel-2 misses them is "
                          "not judged yet. Present day only.")


# What decision each finding can inform. Shown under the finding only when it is measured:
# a "not measured" finding informs nothing.
INFORMS = {
    "h1_water": "Where the coast moved seaward: where coastal checks are needed before more building.",
    "h1_developed": "Where the coast moved seaward: where coastal checks are needed before more building.",
    "heat_reclaimed": "Heat on reclaimed land against land that stayed land: which surface materials "
                      "and how much shading to choose.",
    "heat_december": "Heat on reclaimed land in the cool season too: which surface materials and "
                     "how much shading to choose.",
    "vegetation_check": "Where planting is most likely to cool the ground.",
    "control_noise": "How much of the change could be method error: read the other findings with it.",
    "projection_reclaimed": "Where planning attention goes next. A trend only, not a plan.",
    "projection_all_land": "Where planning attention goes next. A trend only, not a plan.",
    "heat_model": "Comparing design options in What if. It does not promise a temperature.",
}


def with_informs(row):
    """Add the optional 'informs' text to a measured finding."""
    row["informs"] = INFORMS.get(row["id"]) if row["status"] != "not measured" else None
    return row


def write_findings(out, config, summary, run_id):
    tables = config["paths"]["tables"] / "satellite"
    primary = summary["primary_method"]
    rows = [*h1_findings(tables, summary), *heat_findings(tables), control_finding(tables, config),
            *projection_findings(tables), vegetation_finding(tables, primary),
            model_finding(config), h2_finding(config, run_id), accuracy_finding(tables, primary)]
    out.json(f"{FOLDER}/findings.json", [with_informs(row) for row in rows])


# ---------------------------------------------------------------- geometry and copies

def square(config, lat, lon, half):
    from rasterio.warp import transform

    xs, ys = transform("EPSG:4326", config["crs"], [lon], [lat])
    x, y = xs[0], ys[0]
    ring = [(x - half, y - half), (x + half, y - half), (x + half, y + half),
            (x - half, y + half), (x - half, y - half)]
    lons, lats = transform(config["crs"], "EPSG:4326", [p[0] for p in ring], [p[1] for p in ring])
    return {"type": "Polygon", "coordinates": [[[round(a, 6), round(b, 6)]
                                                for a, b in zip(lons, lats)]]}


def write_control(out, config):
    features = []
    for candidate in config.get("control_candidates", []):
        features.append({"type": "Feature", "properties": {
            "name": candidate["name"], "kind": "candidate",
            "chosen": candidate["name"] == config.get("control_aoi")},
            "geometry": square(config, candidate["lat"], candidate["lon"],
                               candidate["half_size_m"])})
    scan = config["paths"]["tables"] / "satellite" / "control_scan.csv"
    if scan.exists() and config.get("control_scan"):
        table = pd.read_csv(scan)
        coastal = table[table["verdict"].isin(["clean", "acceptable", "changed"])]
        half = config["control_scan"]["half_size_m"]
        for row in coastal.itertuples():
            features.append({"type": "Feature", "properties": {
                "name": row.name, "kind": "scan_window", "verdict": row.verdict,
                "water_to_land_ha": number(row.water_to_land_ha),
                "land_to_water_ha": number(row.land_to_water_ha),
                "distance_to_bay_km": number(row.distance_to_bay_km),
                "chosen": row.name == config.get("control_aoi")},
                "geometry": square(config, row.lat, row.lon, half)})
    if features:
        out.json("control.geojson", {"type": "FeatureCollection", "features": features})


SATELLITE_COPIES = ["thermal_class_summary.csv", "thermal_transitions.csv", "thermal_yearly.csv",
                    "projection_shares.csv", "twin_coast_model.csv", "twin_coast_scenarios.csv",
                    "control_change.csv", "control_scan.csv"]
RUN_COPIES = ["environment_windows.csv", "environment_comparison.csv", "thermal_link.csv",
              "transect_stops.csv"]


def copy_tables(out, config, run_id):
    """Copied as they are; their columns are checked by contracts.EXPLORER_CSV_COLUMNS."""
    tables = config["paths"]["tables"]
    sources = [(tables / "satellite" / n, n) for n in SATELLITE_COPIES]
    if run_id:
        sources += [(tables / run_id / n, n) for n in RUN_COPIES]
    copied = []
    for source, name in sources:
        if source.exists():
            shutil.copy(source, out.path(name))
            copied.append(source)
    return copied


# ---------------------------------------------------------------- entry point

def write_explorer(out, config, inputs, run_id=None):
    """Everything the explorer reads. Returns quietly if the satellite study is missing."""
    tables = config["paths"]["tables"] / "satellite"
    summary_path = tables / "change_summary.json"
    inputs += copy_tables(out, config, run_id)
    write_control(out, config)
    if not summary_path.exists():
        return
    summary = read_json(summary_path)
    grid = make_grid(config, "landsat")
    maps = load_maps(config, summary)
    out.json(f"{FOLDER}/grid.json", {
        "crs": config["crs"], "resolution_m": grid.resolution, "width": grid.width,
        "height": grid.height, "bounds_utm": list(grid.bounds),
        "bounds_lonlat": lonlat_bounds(grid), "epochs": summary["epochs"],
        "december_epochs": config["thermal"]["december_epochs"],
        "control_aoi": config.get("control_aoi"), "aoi_name": config["aoi"]["name"],
        "aoi_centre": {"lat": config["aoi"]["lat"], "lon": config["aoi"]["lon"]},
        "tower": config.get("tower"),
        "tower_confirmed": bool(config.get("thermal_link", {}).get("tower_confirmed"))})
    entries = write_layers(out, config, summary, maps, grid)
    picture = next((m for m in out.maps if m["id"] == "study_current_true_colour"), None)
    if picture:  # the Sentinel-2 photo the old dashboard already exports (10 m)
        south, west = picture["bounds_latlon"][0]
        north, east = picture["bounds_latlon"][1]
        entries.insert(0, {"id": "true_colour_now", "mode": "then_now", "group": "true_colour",
                           "title": f"Sentinel-2 {picture['epoch_label']}", "year": None,
                           "epoch": "after", "season": None, "png": picture["file"],
                           "bounds_lonlat": [west, south, east, north], "legend": None,
                           "source": f"Sentinel-2 median of {len(picture['scene_dates'])} scenes, 10 m",
                           "caveat": None, "reliable": True})
    out.json(f"{FOLDER}/layers.json", entries)
    write_pixels(out, maps, grid)
    write_whatif(out, config)
    write_findings(out, config, summary, run_id)
    write_drop_history(out, config, run_id, maps, FOLDER)
    inputs += [p for p in [summary_path, *config["paths"]["maps"].glob("thermal_*.npz"),
                           config["paths"]["maps"] / "projection_yearly_classes.npz",
                           config["paths"]["maps"] / "twin_coast_whatif.npz"] if p.exists()]
