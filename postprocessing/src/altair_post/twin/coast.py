"""Coast twin: a what-if model of August to October land surface temperature.

A calibrated scenario model, not a simulation of the weather. For the after epoch,
every land pixel gives one row: its median Landsat surface temperature and a few
predictors from the median image (NDVI, MNDWI, NDBI, brightness, distance to water).
A straight-line model (standardised linear regression) is fitted, with a random
forest as a comparison. Both are checked with spatial block cross-validation:
every 1 km block is predicted by a model that never saw it.

If the model does not explain enough (twin.coast.min_cv_r2), no scenario is
produced: that is a valid result. Otherwise a scenario changes the predictors of some
pixels (for example bare reclaimed land made as green as the study area's typical
vegetation) and reports how much cooler or warmer the model says the surface would be.

Limits: surface temperature at about 10:30 local time, not air temperature or comfort;
a scenario gives a pixel the median predictors of the target class in this study
area (a simplification: real parks, roofs or channels can be very different); the
model learns from today's coast only.
"""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import ndimage
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..outputs import Recorder, markdown_table
from ..satellite.classify import BARE, BUILT, CLASS_KEYS, CLASSES, VEGETATION, WATER, indices
from ..satellite.preprocess import REFLECTIVE
from ..satellite.report import scale_bar

TITLE = "Aug to Oct land surface temperature, not air temperature"
KELVIN = 273.15
VALUES = {CLASS_KEYS[name]: value for value, name in CLASSES.items()}
LAND = [BUILT, BARE, VEGETATION]


# ---------------------------------------------------------------- predictors

def distance_to_water(water, resolution):
    """Metres from every pixel to the nearest water pixel (0 on water)."""
    is_water = water == 1
    if not is_water.any():
        return np.full(water.shape, np.nan)
    return ndimage.distance_transform_edt(~is_water) * resolution


def predictor_layers(composite, water, resolution):
    bands = dict(zip(REFLECTIVE, composite))
    found = indices(bands)
    return {"ndvi": found["ndvi"], "mndwi": found["mndwi"], "ndbi": found["ndbi"],
            "brightness": (bands["blue"] + bands["green"] + bands["red"]) / 3,
            "distance_to_water_m": distance_to_water(water, resolution)}


def pixel_table(layers, lst_c, land, predictors):
    """Rows: land pixels with every predictor and a temperature. Returns x, y, rows, columns."""
    stack = np.stack([layers[p] for p in predictors], axis=-1)
    usable = land & np.isfinite(lst_c) & np.isfinite(stack).all(axis=-1)
    rows, columns = np.nonzero(usable)
    return stack[usable], lst_c[usable], rows, columns, int(land.sum() - usable.sum())


def block_groups(rows, columns, resolution, block_m):
    block = max(round(block_m / resolution), 1)
    return (rows // block) * 10000 + columns // block


# ---------------------------------------------------------------- models

def new_model(kind, settings):
    if kind == "linear":
        return make_pipeline(StandardScaler(), LinearRegression())
    return RandomForestRegressor(n_estimators=settings["trees"], min_samples_leaf=settings["min_leaf"],
                                 random_state=settings["seed"], n_jobs=-1)


def r2(truth, predicted):
    total = np.sum((truth - truth.mean()) ** 2)
    return float(1 - np.sum((truth - predicted) ** 2) / total) if total > 0 else np.nan


def cross_validate(kind, x, y, groups, settings):
    """Out-of-block predictions, and the same for a 'predict the training mean' baseline."""
    folds = min(settings["folds"], len(np.unique(groups)))
    if folds < 2:
        raise ValueError("cross-validation needs at least two spatial blocks")
    predicted = np.zeros_like(y, dtype=float)
    baseline = np.zeros_like(y, dtype=float)
    for train, test in GroupKFold(folds).split(x, y, groups):
        predicted[test] = new_model(kind, settings).fit(x[train], y[train]).predict(x[test])
        baseline[test] = y[train].mean()
    return predicted, baseline


def metrics(kind, y, predicted, baseline):
    return {"model": kind, "cv_r2": r2(y, predicted),
            "cv_rmse_k": float(np.sqrt(np.mean((y - predicted) ** 2))),
            "baseline_r2": r2(y, baseline),
            "baseline_rmse_k": float(np.sqrt(np.mean((y - baseline) ** 2))),
            "pixels": int(len(y))}


def coefficients(model, predictors, x):
    """Kelvin per standard deviation and per unit of each predictor (linear model)."""
    regression = model[-1]
    scale = model[0].scale_
    return [{"predictor": name, "k_per_sd": float(c), "k_per_unit": float(c / s),
             "sd": float(s), "mean": float(m)}
            for name, c, s, m in zip(predictors, regression.coef_, scale, model[0].mean_)]


# ---------------------------------------------------------------- scenarios

def choose_pixels(candidates, share, placement, distance, rng):
    """Indices (into candidates) of the pixels a scenario changes."""
    count = int(round(share * len(candidates)))
    if placement == "nearest_water":
        order = np.argsort(distance[candidates], kind="stable")
    else:
        order = rng.permutation(len(candidates))
    return candidates[order[:count]]


def apply_scenario(x, scenario, chosen, predictors, class_medians):
    """New predictor rows for the chosen pixels (distance to water is a place, kept)."""
    new = x.copy()
    if scenario.get("brightness_add") is not None:
        new[chosen, predictors.index("brightness")] += scenario["brightness_add"]
        return new
    target = class_medians[scenario["to"]]
    for j, name in enumerate(predictors):
        if name != "distance_to_water_m":
            new[chosen, j] = target[j]
    return new


def clip(new, x):
    """Keep predictors inside the range the model saw. Returns (clipped, pixels clipped)."""
    low, high = x.min(axis=0), x.max(axis=0)
    out = np.clip(new, low, high)
    return out, int((out != new).any(axis=1).sum())


def scenario_effect(model, x, new_x, chosen, target, water_c=None, converted=None):
    """Change in surface temperature per pixel (scenario minus today, both modelled).

    Pixels turned into water get the measured open-water temperature instead (the
    land model does not describe water); their change is against their own
    observed temperature, given as water_c - observed in `converted`.
    """
    change = model.predict(new_x) - model.predict(x)
    if converted is not None:
        change[chosen] = converted
    return {"changed_c": float(change[chosen].mean()) if len(chosen) else np.nan,
            "target_c": float(change[target].mean()) if target.any() else np.nan,
            "study_c": float(change.mean())}


def run_scenarios(fit, settings, rng):
    """All scenarios in twin.coast.scenarios. Refused below the accuracy gate."""
    x, y, predictors = fit["x"], fit["y"], fit["predictors"]
    classes, target = fit["classes"], fit["target"]
    model = fit["model"]
    # A class can lend its "typical" predictors only if it has enough pixels to be typical.
    enough = settings.get("min_profile_px", 1)
    medians = {CLASS_KEYS[name]: np.median(x[classes == value], axis=0)
               for value, name in CLASSES.items()
               if value in LAND and (classes == value).sum() >= enough}
    distance = fit["distance"]
    rows = []
    for scenario in settings["scenarios"]:
        base = {"scenario": scenario["name"], "from": scenario["from"],
                "to": scenario.get("to", ""), "share": scenario["share"],
                "brightness_add": scenario.get("brightness_add"),
                "placement": scenario.get("placement", "random")}
        if not fit["gate_passed"]:
            rows.append({**base, "status": f"not run: model cross-validated R² "
                         f"{fit['cv_r2']:.2f} is below {settings['min_cv_r2']}"})
            continue
        if scenario.get("to") not in (None, "water") and scenario["to"] not in medians:
            rows.append({**base, "status": f"not run: fewer than {enough} {scenario['to']} "
                         "pixels to copy typical values from"})
            continue
        candidates = np.flatnonzero(target & (classes == VALUES[scenario["from"]]))
        chosen = choose_pixels(candidates, scenario["share"], base["placement"], distance, rng)
        if len(chosen) < settings["min_patch_px"]:
            rows.append({**base, "status": f"refused: {len(chosen)} pixels changed, fewer than "
                         f"{settings['min_patch_px']}", "changed_pixels": len(chosen)})
            continue
        result = one_scenario(fit, scenario, chosen, medians, settings, rng)
        rows.append({**base, "status": "ok", **result})
    return pd.DataFrame(rows)


def counterfactual_deltas(fit, settings):
    """Per-pixel what-if layers for the explorer: if this land pixel became class X.

    For each land class with enough pixels to be typical (twin.coast.min_profile_px),
    every land pixel used by the model gets: modelled temperature with the class's
    median predictors (distance to water kept, predictors clipped to the observed
    range) minus modelled temperature today, in degrees C. Pixels that already are
    that class, and pixels outside the model, are NaN. Nothing is produced when the
    model failed its accuracy gate.

    Returns (status, {class key: (rows, columns) array}).
    """
    if not fit["gate_passed"]:
        return (f"not run: model cross-validated R² {fit['cv_r2']:.2f} is below "
                f"{settings['min_cv_r2']}"), {}
    x, classes, predictors = fit["x"], fit["classes"], fit["predictors"]
    shape = fit["water_grid"].shape
    today = fit["model"].predict(x)
    enough = settings.get("min_profile_px", 1)
    layers = {}
    for value, name in CLASSES.items():
        if value not in LAND or (classes == value).sum() < enough:
            continue
        typical = np.median(x[classes == value], axis=0)
        new = x.copy()
        for j, predictor in enumerate(predictors):
            if predictor != "distance_to_water_m":
                new[:, j] = typical[j]
        new, _ = clip(new, x)
        change = (fit["model"].predict(new) - today).astype(np.float32)
        change[classes == value] = np.nan
        grid = np.full(shape, np.nan, np.float32)
        grid[fit["rows"], fit["columns"]] = change
        layers[CLASS_KEYS[name]] = grid
    return "ok", layers


def save_counterfactual(recorder, fit, settings):
    """outputs/maps/twin_coast_whatif.npz, read by the explorer export."""
    status, layers = counterfactual_deltas(fit, settings)
    path = recorder.path("maps", "twin_coast_whatif.npz")
    np.savez_compressed(path, status=np.array(status), model=np.array(settings["primary_model"]),
                        cv_r2=np.array(fit["cv_r2"]), cv_rmse_k=np.array(fit["cv_rmse_k"]),
                        gate=np.array(settings["min_cv_r2"]),
                        targets=np.array(list(layers)),
                        **{f"delta_{k}": v for k, v in layers.items()})
    return recorder.done(path)


def water_scenario_inputs(fit, chosen):
    """New distances to water when some land pixels become water."""
    water = fit["water_grid"].copy()
    water[fit["rows"][chosen], fit["columns"][chosen]] = 1
    distance = distance_to_water(water, fit["resolution"])
    return distance[fit["rows"], fit["columns"]]


def one_scenario(fit, scenario, chosen, medians, settings, rng):
    x, y, predictors, target = fit["x"], fit["y"], fit["predictors"], fit["target"]
    converted = None
    if scenario.get("to") == "water":
        new = x.copy()
        if "distance_to_water_m" in predictors:
            new[:, predictors.index("distance_to_water_m")] = water_scenario_inputs(fit, chosen)
        converted = fit["water_c"] - y[chosen]
    else:
        new = apply_scenario(x, scenario, chosen, predictors, medians)
    new, clipped = clip(new, x)
    effect = scenario_effect(fit["model"], x, new, chosen, target, converted=converted)
    other = scenario_effect(fit["comparison"], x, new, chosen, target, converted=converted)

    # Interval: refit on spatial blocks drawn with replacement (model uncertainty), plus
    # a residual term: cross-validated RMSE over the square root of the number of 1 km
    # blocks the changed pixels touch (errors assumed shared inside a block,
    # independent between blocks; an assumption).
    groups = fit["groups"]
    blocks = np.unique(groups)
    touched = max(len(np.unique(groups[chosen])), 1)
    spread = fit["cv_rmse_k"] / np.sqrt(touched)
    draws = []
    for _ in range(settings["bootstrap_samples"]):
        pick = rng.choice(blocks, len(blocks), replace=True)
        rows = np.concatenate([np.flatnonzero(groups == b) for b in pick])
        model = new_model(settings["primary_model"], settings).fit(x[rows], y[rows])
        found = scenario_effect(model, x, new, chosen, target, converted=converted)
        draws.append(found["changed_c"] + rng.normal(0, spread))
    low, high = np.percentile(draws, [2.5, 97.5])
    hectares = fit["resolution"] ** 2 / 10000
    return {"changed_pixels": int(len(chosen)), "changed_ha": len(chosen) * hectares,
            "change_on_changed_c": effect["changed_c"], "ci_low_c": float(low),
            "ci_high_c": float(high), "change_over_target_c": effect["target_c"],
            "change_over_study_land_c": effect["study_c"],
            "comparison_change_on_changed_c": other["changed_c"], "clipped_pixels": clipped}


# ---------------------------------------------------------------- the whole twin

def median_lst(stack):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(stack.temperature, axis=0) - KELVIN


def calibrate(layers, lst_c, classes, target_grid, water, settings, resolution):
    """Fit both models on the land pixels of one epoch."""
    predictors = list(settings["predictors"])
    land = np.isin(classes, LAND)
    x, y, rows, columns, dropped = pixel_table(layers, lst_c, land, predictors)
    if len(y) < 50:
        raise ValueError(f"too few land pixels with a temperature ({len(y)})")
    groups = block_groups(rows, columns, resolution, settings["block_m"])
    found = {}
    for kind in ("linear", "forest"):
        predicted, baseline = cross_validate(kind, x, y, groups, settings)
        found[kind] = {"metrics": metrics(kind, y, predicted, baseline), "predicted": predicted}
    primary = settings["primary_model"]
    other = "forest" if primary == "linear" else "linear"
    model = new_model(primary, settings).fit(x, y)
    comparison = new_model(other, settings).fit(x, y)
    score = found[primary]["metrics"]
    return {"x": x, "y": y, "rows": rows, "columns": columns, "groups": groups,
            "dropped": dropped, "predictors": predictors, "models": found,
            "model": model, "comparison": comparison, "kind": primary, "classes": classes[rows, columns],
            "target": target_grid[rows, columns], "cv_r2": score["cv_r2"],
            "cv_rmse_k": score["cv_rmse_k"], "gate_passed": score["cv_r2"] >= settings["min_cv_r2"],
            "resolution": resolution, "water_grid": water,
            "distance": distance_to_water(water, resolution)[rows, columns]}


def history(fit, before_layers, before_lst, before_classes, transitions):
    """Apply the after-epoch model to the before epoch (different sensor and dates)."""
    rows = []
    predictors = fit["predictors"]
    for value, name in [(None, "all land"), *[(v, CLASSES[v]) for v in LAND]]:
        land = np.isin(before_classes, LAND) if value is None else before_classes == value
        x, y, _, _, _ = pixel_table(before_layers, before_lst, land, predictors)
        if len(y) == 0:
            rows.append({"check": "model applied to before epoch", "epoch": "before",
                         "group": name, "note": "no pixels"})
            continue
        predicted = fit["model"].predict(x)
        rows.append({"check": "model applied to before epoch", "epoch": "before", "group": name,
                     "observed_c": float(y.mean()), "predicted_c": float(predicted.mean()),
                     "difference_c": float(predicted.mean() - y.mean()),
                     "r2": r2(y, predicted),
                     "rmse_k": float(np.sqrt(np.mean((y - predicted) ** 2))),
                     "n_pixels": int(len(y)),
                     "note": "Landsat 5 before, Landsat 8/9 after: sensor and dates differ"})
    study = transitions[(transitions["area"] == "study") & (transitions["season"] == "aug_oct")]
    for row in study.itertuples():
        for epoch, value in [("before", row.before_lst_c), ("after", row.after_lst_c)]:
            rows.append({"check": "observed by kind of change (thermal_transitions.csv)",
                         "epoch": epoch, "group": row.group, "observed_c": value,
                         "ci_low_c": row.change_ci_low_c if epoch == "after" else np.nan,
                         "ci_high_c": row.change_ci_high_c if epoch == "after" else np.nan,
                         "n_pixels": row.n_pixels,
                         "n_scenes": row.n_scenes_before if epoch == "before" else row.n_scenes_after,
                         "note": "interval is of the change after minus before"
                         if epoch == "after" else ""})
    return pd.DataFrame(rows)


def model_figure(fit, lst_c, grid, flag):
    predicted = np.full(lst_c.shape, np.nan)
    kind = fit["kind"]
    predicted[fit["rows"], fit["columns"]] = fit["models"][kind]["predicted"]
    residual = predicted - np.where(np.isfinite(predicted), lst_c, np.nan)
    low, high = np.nanpercentile(fit["y"], [2, 98])
    fig, axes = plt.subplots(1, 4, figsize=(19, 4.8))
    for ax, values, title, cmap, limits in [
            (axes[0], np.where(np.isin(fit["water_grid"], [1]), np.nan, lst_c), "observed (land)",
             "magma", (low, high)),
            (axes[1], predicted, f"{kind} model, out-of-block prediction", "magma", (low, high)),
            (axes[2], residual, "prediction minus observed", "PuOr_r", (-4, 4))]:
        shown = ax.imshow(values, cmap=cmap, vmin=limits[0], vmax=limits[1], interpolation="nearest")
        ax.set_title(title, fontsize=9)
        ax.axis("off")
        scale_bar(ax, grid.resolution, values.shape[0])
        fig.colorbar(shown, ax=ax, shrink=0.8, label="°C")
    ax = axes[3]
    ax.scatter(fit["y"], fit["models"][kind]["predicted"], s=2, alpha=0.3, color="#0072b2")
    ax.plot([low, high], [low, high], color="black", linewidth=0.8)
    ax.set_xlabel("observed surface temperature (°C)")
    ax.set_ylabel("predicted, out of block (°C)")
    m = fit["models"][kind]["metrics"]
    ax.set_title(f"R² {m['cv_r2']:.2f}, RMSE {m['cv_rmse_k']:.2f} K "
                 f"(mean baseline RMSE {m['baseline_rmse_k']:.2f} K)", fontsize=9)
    fig.suptitle(f"Coast twin, after epoch: {TITLE}{flag}", fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    return fig


def scenario_figure(table, flag):
    ok = table[table["status"] == "ok"]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    if ok.empty:
        ax.text(0.5, 0.5, "no scenario produced:\n" + "\n".join(sorted(set(table["status"]))),
                ha="center", va="center", fontsize=9, wrap=True)
        ax.axis("off")
    else:
        x = np.arange(len(ok))
        error = np.vstack([ok["change_on_changed_c"] - ok["ci_low_c"],
                           ok["ci_high_c"] - ok["change_on_changed_c"]])
        colours = ["#0072b2" if v < 0 else "#d55e00" for v in ok["change_on_changed_c"]]
        ax.bar(x, ok["change_on_changed_c"], color=colours, yerr=error, capsize=3)
        ax.scatter(x, ok["comparison_change_on_changed_c"], color="black", marker="x", zorder=3,
                   label="comparison model")
        ax.axhline(0, color="black", linewidth=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels(ok["scenario"].str.replace("_", " "), rotation=25, ha="right", fontsize=8)
        ax.set_ylabel("change on the changed pixels (°C)")
        ax.legend(frameon=False, fontsize=8)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle(f"What-if scenarios on reclaimed land: {TITLE}{flag}\n"
                 "bars: primary model with 95% interval; blue = cooler", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    return fig


def report_text(fit, model_rows, coefficient_rows, history_table, scenarios, settings, version):
    gate = ("passed: scenarios produced" if fit["gate_passed"] else
            "NOT passed: model not accurate enough for scenarios")
    lines = ["# Coast twin: what-if model of surface temperature", "",
             f"- Code version: {version}",
             f"- {TITLE}; after epoch, Landsat median of scenes, land pixels only",
             f"- Land pixels used: {len(fit['y'])}; left out (a predictor or temperature "
             f"missing): {fit['dropped']}",
             f"- Accuracy gate (cross-validated R² ≥ {settings['min_cv_r2']}, an assumption): {gate}",
             f"- Primary model: {settings['primary_model']}"
             + (f". {settings['primary_choice_note']}" if settings.get("primary_choice_note") else ""),
             "", "## Model accuracy (spatial block cross-validation)", "",
             markdown_table(pd.DataFrame(model_rows), 2), "",
             "The baseline predicts the mean of the training blocks; a useful model must beat it.",
             ""]
    if coefficient_rows:
        lines += ["## Linear model: effect of each predictor", "",
                  markdown_table(pd.DataFrame(coefficient_rows), 3), "",
                  "k_per_sd: kelvin per one standard deviation of the predictor, with the others "
                  "held fixed. Predictors are correlated, so read these as the model's "
                  "bookkeeping, not as separate physical causes.", ""]
    lines += ["## History check", "",
              markdown_table(history_table.drop(columns=["note"], errors="ignore"), 2), "",
              "## Scenarios", "", markdown_table(scenarios, 2), "",
              "## Limits", "",
              "- Surface temperature at about 10:30 local time in August to October. Not air "
              "temperature, not night, not comfort.",
              "- A changed pixel takes the median predictors of the target class in this study "
              "area; distance to water is kept because it is a place, not a surface. Real "
              "parks, roofs or channels can be very different.",
              "- Thermal pixels are 100 m wide: a scenario on a few 30 m pixels is below what the "
              "data can resolve. Patches below the minimum are refused.",
              "- 'Water channel' pixels take the measured open-water temperature; nearby land "
              "gets a new distance to water. Clipped predictors are counted in clipped_pixels.",
              "- The interval combines a spatial-block bootstrap of the model with the "
              "cross-validated error shared within 1 km blocks (an assumption).",
              "- Land classes are not yet checked against human labels.", ""]
    return "\n".join(lines)


def run_coast(config, context):
    """Calibrate on the after epoch, check on the before epoch, then run scenarios."""
    settings = config["twin"]["coast"]
    rng = np.random.default_rng(settings["seed"])
    stacks, water, maps, grid = context["stacks"], context["water"], context["maps"], context["grid"]
    resolution = grid.resolution
    layers = {k: predictor_layers(stacks[k].composite(), water[k], resolution) for k in stacks}
    lst = {k: median_lst(stacks[k]) for k in stacks}
    if settings["target_area"] == "reclaimed":
        target = (maps["before"] == WATER) & np.isin(maps["after"], LAND)
    else:
        target = np.isin(maps["after"], LAND)
    fit = calibrate(layers["after"], lst["after"], maps["after"], target, water["after"],
                    settings, resolution)
    open_water = ndimage.binary_erosion(maps["after"] == WATER,
                                        iterations=config["thermal"]["water_reference_erosion_px"])
    values = lst["after"][open_water & np.isfinite(lst["after"])]
    fit["water_c"] = float(np.median(values)) if values.size else np.nan

    recorder = Recorder(config, context["inputs"], {"twin_coast": settings,
                                                    "analysis": config["analysis"]})
    flag = "" if config["analysis"]["epochs_approved"] else "  [PROVISIONAL epochs]"
    model_rows = [fit["models"][k]["metrics"] for k in ("linear", "forest")]
    for row in model_rows:
        row["role"] = "primary" if row["model"] == settings["primary_model"] else "comparison"
    coefficient_rows = (coefficients(fit["model"], fit["predictors"], fit["x"])
                        if settings["primary_model"] == "linear" else [])
    table = pd.DataFrame(model_rows)
    if coefficient_rows:
        table = pd.concat([table, pd.DataFrame(coefficient_rows).assign(model="linear",
                                                                         role="coefficient")],
                          ignore_index=True)
    recorder.table(table.assign(gate_min_cv_r2=settings["min_cv_r2"],
                                gate_passed=fit["gate_passed"]),
                   "tables", "satellite", "twin_coast_model.csv")
    history_table = history(fit, layers["before"], lst["before"], maps["before"],
                            context["transitions"])
    recorder.table(history_table, "tables", "satellite", "twin_coast_history.csv")
    scenarios = run_scenarios(fit, settings, rng)
    recorder.table(scenarios, "tables", "satellite", "twin_coast_scenarios.csv")
    save_counterfactual(recorder, fit, settings)  # per-pixel what-if layers for the explorer
    recorder.figure(model_figure(fit, lst["after"], grid, flag),
                    "figures", "satellite", "twin_coast_model.png")
    recorder.figure(scenario_figure(scenarios, flag), "figures", "satellite",
                    "twin_coast_scenarios.png")
    recorder.text(report_text(fit, model_rows, coefficient_rows, history_table, scenarios,
                              settings, recorder.version),
                  "tables", "satellite", "twin_coast.md")
    return recorder.written
