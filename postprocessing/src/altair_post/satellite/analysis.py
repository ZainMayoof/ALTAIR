"""Milestone-3 pipeline: train, find epochs, map change and write the results."""

import copy
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import to_rgb

from ..outputs import Recorder, markdown_table
from . import change, validation
from .change import PLATFORMS
from .classify import (CLASS_KEYS, CLASSES, COLOURS, block_cross_validation, class_fractions,
                       classify_forest, new_forest, pure_labels, sample_training, scores,
                       worldcover_labels)
from .fetch import cache_folder, download_all, search_all
from .grid import make_grid
from .preprocess import read_dn
from .report import build_log, scale_bar
from .shoreline import shorelines, to_lonlat, transects
from .stacks import Archive


def training_data(archive, sensor):
    """Features and WorldCover labels of the training year, for one sensor.

    sentinel2: 10 m pixels, WorldCover as it is (edges eroded).
    landsat: 30 m pixels; WorldCover averaged onto the Landsat grid and only pure pixels kept.
    Returns (x, y, groups, stack) or raises ValueError if the data are missing.
    """
    config = archive.config
    settings = config["analysis"]["forest"]
    year = settings["training_year"]
    stack = archive.stack(sensor, (year, year))
    if stack is None or str(year) not in archive.covers:
        raise ValueError(f"training needs accepted {sensor} scenes and WorldCover of {year}")
    worldcover = worldcover_labels(read_dn(archive.covers[str(year)])["map"])
    if sensor == "sentinel2":
        x, y, groups = sample_training(worldcover, stack.composite(), 10, settings)
        return x, y, groups, stack
    labelling = settings["landsat_labels"]
    fractions = class_fractions(worldcover, make_grid(config, "sentinel2"),
                                make_grid(config, "landsat"))
    labels = pure_labels(fractions, labelling["purity"])
    local = {**settings, "edge_erosion_px": labelling["edge_erosion_px"]}
    # One composite per Landsat sensor, all with the same labels: the forest then learns
    # classes that look the same through Landsat 7 and Landsat 8/9, instead of the colours of
    # one particular mix of scenes. The same pixel from two sensors stays in the same
    # spatial block, so cross-validation never tests on a pixel it trained on.
    sensors = pd.Series([PLATFORMS.get(i[:4], i[:4]) for i in stack.ids])
    parts = [sample_training(labels, stack.composite(np.flatnonzero(sensors == name)), 30, local)
             for name in sorted(sensors.unique())]
    x, y, groups = (np.concatenate([part[i] for part in parts]) for i in range(3))
    return x, y, groups, stack


def train(archive, sensor=None):
    """Method B: random forest from one sensor and WorldCover of the same year.

    sensor defaults to analysis.forest.training_sensor. Returns (model, held-out scores, stack).
    The held-out scores are agreement with WorldCover in spatial blocks the model never saw:
    they are not accuracy.
    """
    settings = archive.config["analysis"]["forest"]
    sensor = sensor or settings.get("training_sensor", "sentinel2")
    x, y, groups, stack = training_data(archive, sensor)
    model = new_forest(settings).fit(x, y)
    model.n_jobs = 1  # small predictions are faster on one core
    model.training_sensor = sensor
    held_out = scores(y, block_cross_validation(x, y, groups, settings))
    return model, held_out, stack


def confusion_frame(result):
    frame = pd.DataFrame(result["matrix"], columns=[f"map: {n}" for n in CLASSES.values()])
    frame.insert(0, "truth", list(CLASSES.values()))
    frame["F1"] = [result["f1"][c] for c in CLASSES]
    return frame


def run_classify(config):
    archive = Archive.from_disk(config)
    model, held_out, stack = train(archive)
    recorder = Recorder(config, [cache_folder(config) / "search.json", *archive.paths(stack.ids),
                                 archive.covers[str(config["analysis"]["forest"]["training_year"])]],
                        {"analysis": config["analysis"]})
    recorder.table(confusion_frame(held_out), "tables", "satellite", "forest_cross_validation.csv")
    return archive, model, held_out, recorder


# ---------------------------------------------------------------- figures

def class_image(class_map):
    image = np.zeros((*class_map.shape, 3))
    for value, colour in COLOURS.items():
        image[class_map == value] = to_rgb(colour)
    return image


def rgb_image(composite, maximum):
    image = np.dstack([composite[2], composite[1], composite[0]]) / maximum
    return np.nan_to_num(np.clip(image, 0, 1), nan=1.0)


def class_legend():
    names = {0: "not observed", **CLASSES}
    return [plt.Rectangle((0, 0), 1, 1, facecolor=COLOURS[v], edgecolor="black", linewidth=0.3,
                          label=names[v]) for v in names]


def epoch_title(name, years, stack):
    return f"{name} epoch {years[0]}–{years[1]}\nLandsat, {len(stack.ids)} scenes"


def maps_figure(config, epochs, stacks, composites, maps, method, flag):
    fig, axes = plt.subplots(2, 2, figsize=(10, 10.5))
    for column, key in enumerate(["before", "after"]):
        for row, image in enumerate([
                rgb_image(composites[key], config["satellite"]["quicklook_max_reflectance"]),
                class_image(maps[key])]):
            ax = axes[row, column]
            ax.imshow(image, interpolation="nearest")
            ax.set_title(epoch_title(key, epochs[key], stacks[key]), fontsize=10)
            ax.axis("off")
            scale_bar(ax, config["satellite"]["landsat"]["resolution_m"], image.shape[0])
    fig.legend(handles=class_legend(), loc="lower center", ncol=5, frameon=False)
    fig.suptitle(f"{config['aoi']['name']}: median image and classes "
                 f"(method: {method}){flag}", fontsize=11)
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    return fig


def occurrence_figure(config, epochs, occurrence, flag):
    fig, axes = plt.subplots(1, 3, figsize=(14, 5))
    difference = occurrence["after"] - occurrence["before"]
    panels = [(occurrence["before"], f"water occurrence {epochs['before']}", "Blues", 0, 1),
              (occurrence["after"], f"water occurrence {epochs['after']}", "Blues", 0, 1),
              (difference, "after minus before", "PuOr", -1, 1)]
    for ax, (values, title, cmap, low, high) in zip(axes, panels):
        shown = ax.imshow(values, cmap=cmap, vmin=low, vmax=high, interpolation="nearest")
        ax.set_title(title, fontsize=10)
        ax.axis("off")
        scale_bar(ax, config["satellite"]["landsat"]["resolution_m"], values.shape[0])
        fig.colorbar(shown, ax=ax, shrink=0.8, label="share of scenes that were water")
    fig.suptitle(f"{config['aoi']['name']}: Landsat water occurrence{flag}", fontsize=11)
    return fig


def shoreline_figure(config, composite, grid, lines, rows, flag):
    fig, ax = plt.subplots(figsize=(9, 8))
    left, bottom, right, top = grid.bounds
    ax.imshow(rgb_image(composite, config["satellite"]["quicklook_max_reflectance"]),
              extent=(left, right, bottom, top), interpolation="nearest")
    for key, colour in [("before", "#f0e442"), ("after", "#cc79a7")]:
        for i, line in enumerate(lines[key]):
            ax.plot(line[:, 0], line[:, 1], color=colour, linewidth=1.3,
                    label=f"shoreline, {key} epoch" if i == 0 else None)
    if rows:
        table = pd.DataFrame(rows)
        limit = max(table["movement_m"].abs().quantile(0.95), 1)
        points = ax.scatter(table["x"], table["y"], c=table["movement_m"], cmap="PuOr_r",
                            vmin=-limit, vmax=limit, s=14, edgecolor="black", linewidth=0.2)
        fig.colorbar(points, ax=ax, shrink=0.8,
                     label="net movement (m), positive = land advanced")
    ax.set_xlim(left, right)
    ax.set_ylim(bottom, top)
    ax.plot([left + 200, left + 1200], [bottom + 200] * 2, color="white", linewidth=4)
    ax.text(left + 200, bottom + 280, "1 km", color="white", fontsize=8)
    ax.set_xlabel("easting (m)")
    ax.set_ylabel("northing (m)")
    ax.ticklabel_format(useOffset=False, style="plain")
    ax.legend(loc="upper left", fontsize=8)
    ax.set_title(f"{config['aoi']['name']}: shorelines and transects, "
                 f"{config['crs']}{flag}", fontsize=10)
    return fig


def series_figure(config, series, epochs, flag):
    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    minimum = config["analysis"]["min_scenes_per_year"]
    panels = [(axes[0], [("water_pct", "water", "#0072b2", "o")], "Water (% of observed area)"),
              (axes[1], [("built_bare_pct_forest", "forest", "#d55e00", "o"),
                         ("built_bare_pct_rules", "rules", "#009e73", "s")],
               "Built-up + bare/reclaimed (%)")]
    full = series.set_index("year").reindex(
        range(int(series["year"].min()), int(series["year"].max()) + 1))
    for ax, columns, label in panels:
        for column, name, colour, marker in columns:
            ax.plot(full.index, full[column], color=colour, linewidth=1.5, label=name)
            solid = full["scenes"] >= minimum
            few = (full["scenes"] > 0) & ~solid
            ax.plot(full.index[solid], full[column][solid], marker, color=colour, markersize=5)
            ax.plot(full.index[few], full[column][few], marker, color=colour, markersize=5,
                    markerfacecolor="white")
        for key, years in epochs.items():
            ax.axvspan(years[0] - 0.4, years[1] + 0.4, color="#52514e", alpha=0.08)
            ax.text(np.mean(years), 1.01, key, transform=ax.get_xaxis_transform(),
                    ha="center", fontsize=8)
        ax.set_ylabel(label, fontsize=9)
        ax.grid(color="#e1e0d9", linewidth=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    axes[1].legend(frameon=False, fontsize=8)
    axes[1].set_xlabel(f"Year (months {config['satellite']['months']}); hollow marker = fewer "
                       f"than {minimum} scenes; line breaks = no data")
    fig.suptitle(f"{config['aoi']['name']}: yearly Landsat series{flag}", fontsize=11)
    return fig


# ---------------------------------------------------------------- one area

def compare_epochs(archive, model, epochs):
    """Everything computed for one area between the two epochs (Landsat only)."""
    config, settings = archive.config, archive.config["analysis"]
    grid = make_grid(config, "landsat")
    stacks = {k: archive.stack("landsat", years) for k, years in epochs.items()}
    empty = [k for k, s in stacks.items() if s is None]
    if empty:
        raise ValueError(f"{config['aoi']['name']}: no accepted Landsat scenes in epoch {empty}")
    composites = {k: s.composite() for k, s in stacks.items()}
    water = {k: s.water_map(settings["water_occurrence"]) for k, s in stacks.items()}
    result = {"grid": grid, "stacks": stacks, "composites": composites, "water": water,
              "occurrence": {k: s.occurrence() for k, s in stacks.items()}, "methods": {}}
    for method in change.METHODS:
        maps = {k: change.classify(method, composites[k], water[k], model, settings)
                for k in stacks}
        common = (maps["before"] > 0) & (maps["after"] > 0)
        areas = {k: change.areas(maps[k], common, grid.resolution) for k in maps}
        interval, cells = change.bootstrap(stacks, model, method, common, settings,
                                           grid.resolution)
        rows = []
        for name in [*CLASSES.values(), "built-up + bare/reclaimed"]:
            totals = {k: {**a, **change.groups(a)}[name] for k, a in areas.items()}
            values = [v for v, n in CLASSES.items() if n == name]
            edge = [change.boundary_error_ha(maps[k], v, common, grid.resolution)
                    for k in maps for v in values]
            if not values:  # the combined land group has its edge against water
                edge = [change.boundary_error_ha(maps[k], 1, common, grid.resolution) for k in maps]
            rows.append({"method": method, "class": name, "before_ha": totals["before"],
                         "after_ha": totals["after"],
                         "change_ha": totals["after"] - totals["before"],
                         "bootstrap_low_ha": interval[name][0],
                         "bootstrap_high_ha": interval[name][1],
                         "boundary_error_ha": float(np.hypot(*edge)),
                         "compared_area_ha": common.sum() * grid.resolution ** 2 / 10000})
        result["methods"][method] = {
            "maps": maps, "areas": pd.DataFrame(rows),
            "matrix": change.change_matrix(
                np.where(common, maps["before"], 0), np.where(common, maps["after"], 0),
                grid.resolution).assign(ci_low=cells[0], ci_high=cells[1])}
    return result


def control_area(config, candidate, model, epochs, refresh):
    """Same processing on a stretch of coast that was (we think) not reclaimed."""
    local = copy.deepcopy({k: v for k, v in config.items() if not k.startswith("_")})
    local.update({k: v for k, v in config.items() if k.startswith("_")})
    local["aoi"] = candidate
    local["satellite"]["coreg_box"] = None
    scenes = search_all(local, refresh=refresh)

    def wanted(scene):
        year = int(scene["datetime"][:4])
        if scene["sensor"] == "worldcover":
            return True
        if scene["sensor"] == "landsat":
            return any(a <= year <= b for a, b in epochs.values())
        return year == epochs["after"][1]

    scenes = [s for s in scenes if wanted(s)]
    failures = download_all(scenes, local)
    log, _, _ = build_log(scenes, failures, local, review=False)
    archive = Archive(local, log, scenes)
    return archive, compare_epochs(archive, model, epochs)


def save_control(recorder, archive, model, found, epochs, primary):
    """Maps and tables of the chosen control area, for the export."""
    for key in epochs:
        for name, arrays in [
                (f"control_classes_{primary}_{key}.npz", {"classes": found["methods"][primary]["maps"][key]}),
                (f"control_composite_{key}.npz", {"composite": found["composites"][key]})]:
            path = recorder.path("maps", name)
            np.savez_compressed(path, **arrays)
            recorder.done(path)
    recorder.table(found["methods"][primary]["matrix"], "tables", "satellite",
                   "control_change_matrix.csv")
    years = sorted({y for a, b in epochs.values() for y in range(a, b + 1)})
    recorder.table(change.yearly_classes(archive, model, years, "control"),
                   "tables", "satellite", "control_area_by_class.csv")
    return {k: s.dates for k, s in found["stacks"].items()}


# ---------------------------------------------------------------- everything

def accuracy_rows(config, result, epochs):
    rows = []
    for key, years in epochs.items():
        name = f"{years[0]}_{years[1]}"
        for method in change.METHODS:
            found = validation.accuracy(result["methods"][method]["maps"][key],
                                        result["grid"], config, name)
            base = {"epoch": key, "years": f"{years[0]}-{years[1]}", "method": method,
                    "reference": "human labels"}
            if found is None:
                rows.append({**base, "points": 0, "status": "not measured: no labels yet"})
                continue
            estimate = validation.area_estimates(result["methods"][method]["maps"][key],
                                                 result["grid"], config, name)
            rows.append({**base, "points": found["points"], "status": "measured",
                         "overall": found["overall"], "kappa": found["kappa"],
                         "area_weighted_overall": found["area_weighted_overall"],
                         "overall_stratified": estimate["overall"],
                         "overall_stratified_se": estimate["overall_se"],
                         **{f"f1_{n}": found["f1"][c] for c, n in CLASSES.items()}})
    return rows


def adjusted_area_rows(config, result, epochs):
    """Areas corrected with human labels (area_adjusted.csv); 'not measured' without labels."""
    rows = []
    for key, years in epochs.items():
        name = f"{years[0]}_{years[1]}"
        for method in change.METHODS:
            base = {"epoch": key, "years": f"{years[0]}-{years[1]}", "method": method}
            found = validation.area_estimates(result["methods"][method]["maps"][key],
                                              result["grid"], config, name)
            if found is None:
                rows.append({**base, "status": "not measured: no labels yet"})
                continue
            for row in found["table"].to_dict("records"):
                rows.append({**base, "status": "measured", **row,
                             "labelled_points": found["points"], "unsure_points": found["unsure"],
                             "estimator": found["estimator"]})
    return pd.DataFrame(rows)


def compare_training(archive, main_model, main_held_out):
    """Train on the other sensor too and compare both on the same Landsat evidence.

    Returns (comparison table, per-year Landsat sensor agreement, models by training sensor).
    """
    settings = archive.config["analysis"]["forest"]
    chosen = getattr(main_model, "training_sensor", settings.get("training_sensor", "sentinel2"))
    other = "sentinel2" if chosen == "landsat" else "landsat"
    models, held = {chosen: main_model}, {chosen: main_held_out}
    try:
        models[other], held[other], _ = train(archive, other)
    except ValueError as error:
        print(f"training on {other} for comparison: {error}")
    x, y, _, _ = training_data(archive, "landsat")
    rows = []
    for sensor, model in models.items():
        on_landsat = held[sensor] if sensor == "landsat" else scores(y, model.predict(x))
        rows.append({"training_sensor": sensor, "used_for_maps": sensor == chosen,
                     "own_pixels_cv_overall": held[sensor]["overall"],
                     "own_pixels_cv_kappa": held[sensor]["kappa"],
                     "landsat_pure_cells_overall": on_landsat["overall"],
                     **{f"landsat_pure_cells_f1_{CLASS_KEYS[n]}": on_landsat["f1"][c]
                        for c, n in CLASSES.items()}})
    names = {"rules (no training)": None,
             **{f"forest trained on {sensor}": model for sensor, model in models.items()}}
    agreement = change.landsat_sensor_agreement(archive, names)
    if not agreement.empty:
        means = agreement.groupby(["model", "first", "second"])[
            ["agreement_pct", "built_bare_swap_pct_of_land"]].mean()
        for row in rows:
            for (model, first, second), values in means.iterrows():
                if model == f"forest trained on {row['training_sensor']}":
                    pair = f"{first} vs {second}".replace(" ", "_").replace("/", "-")
                    row[f"{pair}_agreement_pct"] = values["agreement_pct"]
                    row[f"{pair}_built_bare_swap_pct"] = values["built_bare_swap_pct_of_land"]
    return pd.DataFrame(rows), agreement, models


def sentinel2_epoch_composite(archive, years):
    """Median of the yearly Sentinel-2 medians over the epoch (one year in memory at a time)."""
    yearly = [s.composite() for y in range(years[0], years[1] + 1)
              if (s := archive.stack("sentinel2", (y, y))) is not None]
    if not yearly:
        return None
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return np.nanmedian(np.stack(yearly), axis=0)


def class_scores(found, epoch, method, reference):
    matrix = found["matrix"]
    rows = []
    for i, (value, name) in enumerate(CLASSES.items()):
        mapped, truth = matrix[:, i].sum(), matrix[i].sum()
        rows.append({"epoch": epoch, "method": method, "class": CLASS_KEYS[name],
                     "precision": matrix[i, i] / mapped if mapped else np.nan,
                     "recall": matrix[i, i] / truth if truth else np.nan,
                     "f1": found["f1"][value], "support": found["support"][value],
                     "overall_accuracy": found["overall"], "kappa": found["kappa"],
                     "reference": reference})
    return rows


def per_class_rows(config, result, epochs, held_out):
    year = config["analysis"]["forest"]["training_year"]
    rows = class_scores(held_out, str(year), "forest", "worldcover")
    for key, years in epochs.items():
        for method in change.METHODS:
            found = validation.accuracy(result["methods"][method]["maps"][key], result["grid"],
                                        config, f"{years[0]}_{years[1]}")
            if found:
                rows += class_scores(found, key, method, "human_labels")
    return rows


def verdict(areas, controls, method, adjusted=None):
    """H1 against H0 for one method.

    With human labels for both epochs, the change of the label-corrected areas is used, with
    its 95% interval from the sampling error; the control coast still sets the method-noise
    limit. Without labels: the map areas, bootstrap over scenes and boundary error.
    """
    results = {}
    for name, sign in [("water", -1), ("built-up + bare/reclaimed", 1)]:
        row = areas[(areas["method"] == method) & (areas["class"] == name)].iloc[0]
        noise = [abs(100 * c["change_ha"] / c["compared_area_ha"]) for c in controls
                 if c["method"] == method and c["class"] == name]
        corrected = None
        if adjusted is not None and "adjusted_ha" in adjusted:
            pick = adjusted[(adjusted["method"] == method) & (adjusted["class"] == name)]
            pick = pick.set_index("epoch")
            if {"before", "after"} <= set(pick.index) and pick["adjusted_ha"].notna().all():
                corrected = pick
        if corrected is not None:
            change_ha = corrected.loc["after", "adjusted_ha"] - corrected.loc["before", "adjusted_ha"]
            se = float(np.hypot(corrected.loc["after", "se_ha"], corrected.loc["before", "se_ha"]))
            interval = (change_ha - 1.96 * se, change_ha + 1.96 * se)
            share = 100 * change_ha / row["compared_area_ha"]
            limit = max(noise, default=0.0)
            basis = "label-corrected areas (human labels)"
        else:
            share = 100 * row["change_ha"] / row["compared_area_ha"]
            interval = (row["bootstrap_low_ha"], row["bootstrap_high_ha"])
            limit = max([100 * row["boundary_error_ha"] / row["compared_area_ha"], *noise])
            basis = "map areas (no human labels)"
        excludes_zero = interval[1] < 0 if sign < 0 else interval[0] > 0
        results[name] = {"change_points": share, "error_limit_points": limit,
                         "interval_ha": [float(interval[0]), float(interval[1])], "basis": basis,
                         "beyond_error": bool(excludes_zero and sign * share > limit)}
    return results


def built_bare_note(controls):
    """How much the method moves between built-up and bare/reclaimed on unchanged coasts."""
    if not controls:
        return None
    frame = pd.DataFrame(controls)
    swaps = []
    for (area, method), group in frame.groupby(["area", "method"]):
        values = group.set_index("class")["change_ha"]
        swaps.append({"area": area, "method": method,
                      "built_change_ha": values.get("built-up", np.nan),
                      "bare_change_ha": values.get("bare/reclaimed", np.nan),
                      "developed_change_ha": values.get("built-up + bare/reclaimed", np.nan)})
    return pd.DataFrame(swaps)


def run_analysis(config, refresh=False):
    archive, model, held_out, recorder = run_classify(config)
    settings = config["analysis"]
    comparison, sensor_years, models = compare_training(archive, model, held_out)
    # Sentinel-2 maps (recent classes, since WorldCover, CanSat comparison) use the model
    # trained on Sentinel-2, Landsat maps the one trained on Landsat: no model is applied to
    # a sensor it did not learn from, unless only one could be trained.
    s2_model = models.get("sentinel2", model)
    landsat_model = models.get("landsat", model)
    recorder.table(comparison, "tables", "satellite", "training_sensor_comparison.csv")
    if not sensor_years.empty:
        recorder.table(sensor_years, "tables", "satellite", "landsat_sensor_agreement.csv")
    years = archive.log["date"].str[:4].astype(int)
    series = change.yearly_series(archive, model, range(years.min(), years.max() + 1))
    epochs, proposal, approved = change.chosen_epochs(series, settings)
    flag = "" if approved else "  [PROVISIONAL epochs, not yet approved]"
    result = compare_epochs(archive, model, epochs)
    used = [i for s in result["stacks"].values() for i in s.ids]
    recorder.inputs += [config["paths"]["tables"] / "satellite" / "scene_log.csv",
                        *archive.paths(used)]
    recorder.table(series, "tables", "satellite", "area_timeseries.csv")
    recorder.table(change.yearly_classes(archive, model, range(years.min(), years.max() + 1)),
                   "tables", "satellite", "area_by_class.csv")
    recorder.figure(series_figure(config, series, epochs, flag),
                    "figures", "satellite", "yearly_series.png")

    areas = pd.concat([result["methods"][m]["areas"] for m in change.METHODS])
    recorder.table(areas, "tables", "satellite", "area_change.csv")
    grid = result["grid"]
    for method in change.METHODS:
        data = result["methods"][method]
        recorder.table(data["matrix"], "tables", "satellite", f"change_matrix_{method}.csv")
        recorder.figure(maps_figure(config, epochs, result["stacks"], result["composites"],
                                    data["maps"], method, flag),
                        "figures", "satellite", f"class_maps_{method}.png")
        for key in epochs:
            path = recorder.path("maps", f"classes_{method}_{key}.npz")
            np.savez_compressed(path, classes=data["maps"][key],
                                scene_dates=np.array(result["stacks"][key].dates))
            recorder.done(path)
    for key in epochs:
        path = recorder.path("maps", f"composite_{key}.npz")
        np.savez_compressed(path, composite=result["composites"][key],
                            occurrence=result["occurrence"][key])
        recorder.done(path)
    recorder.figure(occurrence_figure(config, epochs, result["occurrence"], flag),
                    "figures", "satellite", "water_occurrence.png")

    lines = {k: shorelines(result["water"][k], grid, settings["shoreline"]) for k in epochs}
    rows = transects(result["water"]["before"], result["water"]["after"], grid,
                     settings["shoreline"])
    recorder.table(pd.DataFrame(rows, columns=["x", "y", "seaward_x", "seaward_y",
                                               "movement_m", "note"]),
                   "tables", "satellite", "transects.csv")
    recorder.figure(shoreline_figure(config, result["composites"]["after"], grid, lines, rows, flag),
                    "figures", "satellite", "shorelines.png")
    recorder.json({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"epoch": key, "years": epochs[key]},
         "geometry": {"type": "LineString", "coordinates": to_lonlat(line, grid.crs)}}
        for key in epochs for line in lines[key]]}, "maps", "shorelines.geojson")

    primary = settings["primary_method"]
    for key, span in epochs.items():
        name = f"{span[0]}_{span[1]}"
        validation.make_points(result["methods"][primary]["maps"][key], grid, config, name)
        pictures = {"Landsat 30 m": (result["composites"][key], grid)}
        if key == "after":
            recent_composite = sentinel2_epoch_composite(archive, span)
            if recent_composite is not None:
                pictures["Sentinel-2 10 m"] = (recent_composite, make_grid(config, "sentinel2"))
        validation.chip_pages(pictures, config, name, f"{key} epoch {span[0]}-{span[1]}",
                              recorder, after_epoch=key == "after")
    accuracy = pd.DataFrame(accuracy_rows(config, result, epochs))
    adjusted = adjusted_area_rows(config, result, epochs)
    recorder.table(adjusted, "tables", "satellite", "area_adjusted.csv")
    cross = {"epoch": "training year", "years": str(settings["forest"]["training_year"]),
             "method": "forest", "reference": "WorldCover (agreement, NOT accuracy)",
             "points": sum(held_out["support"].values()), "status": "measured",
             "overall": held_out["overall"], "kappa": held_out["kappa"],
             **{f"f1_{n}": held_out["f1"][c] for c, n in CLASSES.items()}}
    accuracy = pd.concat([accuracy, pd.DataFrame([cross])], ignore_index=True)
    recorder.table(accuracy, "tables", "satellite", "accuracy.csv")
    recorder.table(pd.DataFrame(per_class_rows(config, result, epochs, held_out)),
                   "tables", "satellite", "accuracy_by_class.csv")

    recent = archive.stack("sentinel2", (epochs["after"][1], epochs["after"][1]))
    if recent is not None:
        path = recorder.path("maps", "classes_recent_sentinel2.npz")
        water = recent.water_map(settings["water_occurrence"])
        np.savez_compressed(path, classes=classify_forest(s2_model, recent.composite(), water),
                            scene_dates=np.array(recent.dates))
        recorder.done(path, archive.paths(recent.ids))

    sensors = change.sensor_agreement(archive, s2_model, epochs["after"], landsat_model)
    if sensors:
        recorder.table(sensors["table"], "tables", "satellite", "sensor_agreement.csv")
    band = config["coast_check"]["sometimes_water"]
    recent_maps = change.recent_maps(archive, s2_model, epochs["after"][1])
    since = change.since_reference(archive, s2_model, epochs["after"][1], recent_maps)
    water_note = None
    if since is not None:
        recorder.table(since, "tables", "satellite", "since_worldcover.csv")
        water_note = change.water_loss_note(recent_maps, band)
        recorder.table(water_note, "tables", "satellite", "since_worldcover_water_note.csv")
    vegetation = change.vegetation_check(
        {m: result["methods"][m]["maps"]["after"] for m in change.METHODS},
        result["water"]["before"], result["occurrence"], band, grid.resolution)
    recorder.table(vegetation, "tables", "satellite", "vegetation_check.csv")
    temperature = change.surface_temperature(result["stacks"]["after"], result["water"]["before"],
                                             result["water"]["after"])
    recorder.table(temperature, "tables", "satellite", "surface_temperature.csv")

    control_rows, control_since, control_dates = [], [], None
    for old in ["control_change_matrix.csv", "control_area_by_class.csv"]:
        (config["paths"]["tables"] / "satellite" / old).unlink(missing_ok=True)
    for candidate in config["control_candidates"]:
        print(f"control candidate: {candidate['name']}", flush=True)
        local, found = control_area(config, candidate, model, epochs, refresh)
        data = found["methods"][primary]
        recorder.figure(maps_figure(local.config, epochs, found["stacks"], found["composites"],
                                    data["maps"], primary, flag),
                        "figures", "satellite", f"control_{candidate['name']}.png")
        for method in change.METHODS:
            frame = found["methods"][method]["areas"]
            control_rows += frame.assign(area=candidate["name"]).to_dict("records")
        if candidate["name"] == config["control_aoi"]:
            control_dates = save_control(recorder, local, model, found, epochs, primary)
        later = change.since_reference(local, s2_model, epochs["after"][1])
        if later is not None:
            control_since += later.assign(area=candidate["name"]).to_dict("records")
    chosen = config["control_aoi"]
    if chosen and chosen not in [c["name"] for c in config["control_candidates"]]:
        raise ValueError(f"control_aoi '{chosen}' is not one of control_candidates")
    if control_rows:
        recorder.table(pd.DataFrame(control_rows), "tables", "satellite", "control_change.csv")
    if control_since:
        recorder.table(pd.DataFrame(control_since), "tables", "satellite",
                       "control_since_worldcover.csv")
    if chosen:
        control_rows = [r for r in control_rows if r["area"] == chosen]

    verdicts = {m: verdict(areas, control_rows, m, adjusted) for m in change.METHODS}
    summary = {"aoi": config["aoi"]["name"], "epochs": epochs, "epochs_approved": approved,
               "proposal": proposal, "control_area": chosen, "primary_method": primary,
               "scenes": {k: len(s.ids) for k, s in result["stacks"].items()},
               "scene_dates": {k: s.dates for k, s in result["stacks"].items()},
               "control_scene_dates": control_dates,
               "verdicts": verdicts,
               "sensor_agreement_pct": sensors["agreement_pct"] if sensors else None,
               "human_labels": int(accuracy.loc[accuracy["reference"] == "human labels",
                                                "points"].sum()),
               "training_sensor": getattr(model, "training_sensor", None)}
    recorder.json(summary, "tables", "satellite", "change_summary.json")
    extras = {"comparison": comparison, "adjusted": adjusted, "vegetation": vegetation,
              "water_note": water_note, "swaps": built_bare_note(control_rows)}
    recorder.text(summary_text(summary, areas, control_rows, rows, accuracy, sensors, since,
                               temperature, recorder.version, extras),
                  "tables", "satellite", "change_summary.md")
    return recorder.written


def headline(s, areas):
    """The developed-land and water result in one plain paragraph."""
    method = s["primary_method"]
    lines = ["## Headline: developed land and water", ""]
    for name, label in [("built-up + bare/reclaimed", "Developed land (built-up + bare/reclaimed)"),
                        ("water", "Water")]:
        row = areas[(areas["method"] == method) & (areas["class"] == name)].iloc[0]
        found = s["verdicts"][method][name]
        lines.append(f"- {label}: {row['before_ha']:.0f} ha before, {row['after_ha']:.0f} ha after, "
                     f"change {row['change_ha']:+.0f} ha ({found['change_points']:+.1f} % of the area; "
                     f"{'beyond' if found['beyond_error'] else 'NOT beyond'} the error limit of "
                     f"{found['error_limit_points']:.1f} %, {found['basis']})")
    lines += ["", "Developed land is the headline because telling built-up from bare/reclaimed "
              "apart is not proven (next section). The separate classes are kept in the tables.", ""]
    return lines


def built_bare_text(swaps, comparison):
    lines = ["## Why built-up and bare/reclaimed are reported together", ""]
    if swaps is not None and not swaps.empty:
        lines += ["On control coasts (assumed unchanged) the method still moves land between the "
                  "two classes, while developed land as a whole changes much less:", "",
                  markdown_table(swaps, 0), ""]
    if comparison is not None and not comparison.empty:
        swap_columns = [c for c in comparison.columns if c.endswith("_built_bare_swap_pct")]
        for row in comparison.to_dict("records"):
            parts = [f"{c.replace('_built_bare_swap_pct', '').replace('_', ' ')}: "
                     f"{row[c]:.0f}% of land" for c in swap_columns if pd.notna(row.get(c))]
            if parts:
                lines.append(f"- Same year, two Landsat sensors, forest trained on "
                             f"{row['training_sensor']}: land swapped between built-up and bare "
                             f"({'; '.join(parts)})")
        lines.append("")
    lines += ["Until human labels show otherwise, a claim like 'reclaimed land became buildings' "
              "is not supported by these maps; 'water became developed land' is.", ""]
    return lines


def training_text(s, comparison):
    if comparison is None or comparison.empty:
        return []
    shown = comparison.drop(columns=[c for c in comparison.columns if "_f1_" in c])
    return [f"## Training sensor (maps made with the forest trained on {s['training_sensor']})", "",
            "All figures are agreement with WorldCover 2021, not accuracy. 'landsat pure cells' "
            "tests both models on the same 30 m Landsat pixels of 2021 (for the Landsat model, in "
            "spatial blocks it did not train on). Sensor columns compare maps of the same year "
            "from two Landsat sensors: higher agreement means a change between epochs is less "
            "likely to be a sensor effect.", "", markdown_table(shown, 3), ""]


def checks_text(extras):
    lines = []
    vegetation = extras.get("vegetation")
    if vegetation is not None and not vegetation.empty:
        lines += ["## Vegetation check (after epoch)", "",
                  "Vegetation on pixels that were water, or are water only in some scenes, may be "
                  "algae, seagrass or a wet tidal flat rather than planted greenery. Human labels "
                  "decide.", "", markdown_table(vegetation), ""]
    note = extras.get("water_note")
    if note is not None:
        lines += ["## Water 'lost' since WorldCover 2021 (note only)", "",
                  "Where WorldCover calls water and the recent Sentinel-2 map calls land. Inside "
                  "sometimes-water this is likely tide or the water index, not new reclamation.", "",
                  markdown_table(note), ""]
    adjusted = extras.get("adjusted")
    if adjusted is not None and "adjusted_ha" in adjusted:
        lines += ["## Areas corrected with human labels", "",
                  markdown_table(adjusted[adjusted["status"] == "measured"][
                      ["epoch", "method", "class", "mapped_ha", "adjusted_ha", "ci_low_ha",
                       "ci_high_ha", "users_accuracy", "producers_accuracy"]], 2), ""]
    else:
        lines += ["## Areas corrected with human labels", "",
                  "not measured: no labels yet. Label the points (labelling_<epoch>.html, "
                  "docs/labelling_guide.md) and run the change stage again.", ""]
    return lines


def summary_text(s, areas, controls, rows, accuracy, sensors, since, temperature, version,
                 extras=None):
    extras = extras or {}
    epochs, proposal = s["epochs"], s["proposal"]
    state = "approved" if s["epochs_approved"] else "PROVISIONAL (proposed, not approved)"
    lines = ["# Coastal change", "", f"- Study area: {s['aoi']}; code version {version}",
             f"- Epochs: before {epochs['before']}, after {epochs['after']}: {state}",
             f"- Early water level {proposal['baseline_water_pct']:.1f}%; first year clearly "
             f"and lastingly below it (years with enough scenes): {proposal['first_changed_year']}",
             f"- Scenes: {s['scenes']}",
             f"- Control area: {s['control_area'] or 'not chosen: all candidates are counted'}",
             f"- Forest trained on: {s.get('training_sensor')}",
             f"- Human validation labels: {s['human_labels']}", ""]
    lines += headline(s, areas)
    lines += built_bare_text(extras.get("swaps"), extras.get("comparison"))
    lines += ["## Area per class (hectares)", "",
              markdown_table(areas.drop(columns="compared_area_ha")), "",
              "## H1 against H0", ""]
    for method, found in s["verdicts"].items():
        for name, v in found.items():
            lines.append(f"- {method}, {name}: {v['change_points']:+.1f} % of area; error limit "
                         f"{v['error_limit_points']:.1f} %; basis: {v['basis']}: "
                         f"{'beyond error' if v['beyond_error'] else 'NOT beyond error'}")
    lines += ["", "The error limit is the smallest change we claim to resolve. Without human "
              "labels, classification error itself is not measured.", ""]
    lines += training_text(s, extras.get("comparison"))
    if controls:
        frame = pd.DataFrame(controls)[["area", "method", "class", "change_ha", "compared_area_ha"]]
        lines += ["## Control candidates (apparent change)", "", markdown_table(frame), ""]
    if rows:
        moved = pd.DataFrame(rows)
        good = moved[moved["note"] == ""]["movement_m"]
        lines += ["## Shoreline transects", "",
                  f"- {len(moved)} transects; {len(good)} found the new shoreline",
                  f"- Of those: median movement {good.median():.0f} m; "
                  f"{100 * (good > 30).mean():.0f}% advanced over 30 m; "
                  f"{100 * (good < -30).mean():.0f}% retreated over 30 m", ""]
    lines += ["## Accuracy", "", markdown_table(accuracy[["epoch", "method", "reference", "points",
                                                         "status", "overall", "kappa"]]
                                                .astype(object).fillna(np.nan), 2), ""]
    lines += checks_text(extras)
    if sensors:
        lines += [f"## Sentinel-2 map against Landsat map ({epochs['after']})", "",
                  f"Pixels with the same class: {sensors['agreement_pct']:.0f}%", "",
                  markdown_table(sensors["table"]), ""]
    if since is not None:
        lines += ["## Since WorldCover 2021", "", "Method differences are mixed into these "
                  "numbers; compare with control_since_worldcover.csv.", "",
                  markdown_table(since), ""]
    means = temperature.drop(columns=["date", "scene_id"]).mean()
    lines += ["## Landsat surface temperature, mean of scene medians (not air temperature)", ""]
    lines += [f"- {name}: {value:.1f}" for name, value in means.items() if np.isfinite(value)]
    lines += [f"- scenes: {len(temperature)}", ""]
    return "\n".join(lines)
