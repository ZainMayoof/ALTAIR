"""What the reclaimed land may become if past trends continue.

This is a trend projection, not a forecast. It extends the class changes seen
in Landsat since 2011 and knows nothing about real development plans.

Steps:
  P1  one class map per year (Landsat, the same months every year)
  P2  masks: reclaimed land (water in the before epoch, land in the after epoch)
      and, for context, all land in the after epoch
  P3  a persistence filter against classifier flicker, then transition rates over
      multi-year steps (a Markov chain: the share of each class that becomes each
      other class in one step)
  P4  a backtest: rates fitted on early years predict later years, compared with
      a "nothing changes" baseline
  P5  projection to future years with block-bootstrap intervals, and an optional
      link to the surface temperature of each class
"""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ..outputs import Recorder, markdown_table
from .change import classify
from .classify import CLASSES, COLOURS, WATER
from .fetch import cache_folder
from .grid import make_grid
from .stacks import Archive

# Two ways of grouping the classes. Values are the class numbers of classify.py.
FOUR = {"name": "4 classes", "classes": list(CLASSES.values()),
        "lookup": [0, 1, 2, 3, 4]}  # class number -> position + 1 in "classes"
COARSE = {"name": "3 classes", "classes": ["water", "developed (built-up + bare)", "vegetation"],
          "lookup": [0, 1, 2, 2, 3]}
SCHEMES = [COARSE, FOUR]
SCHEME_COLOURS = {"water": COLOURS[1], "built-up": COLOURS[2], "bare/reclaimed": "#e69f00",
                  "vegetation": COLOURS[4], "developed (built-up + bare)": "#cc79a7"}
NAMES = {"built_up": "built-up", "bare_reclaimed": "bare/reclaimed"}


# ---------------------------------------------------------------- pure functions

def persistence_filter(maps, persist):
    """Keep a class change only when it holds for `persist` years in a row.

    maps: (years, rows, columns) class numbers, 0 = not observed that year.
    A class at year t is accepted if the `persist` years starting at t all show it
    (near the end of the series, the last `persist` years are used instead).
    Otherwise the pixel keeps the class it had. The first observed class of a
    pixel is always accepted, so that it has a starting point.
    """
    count = len(maps)
    size = min(persist, count)
    out = np.zeros_like(maps)
    current = np.zeros(maps.shape[1:], maps.dtype)
    for t in range(count):
        start = min(t, count - size)
        window = maps[start:start + size]
        candidate = maps[t]
        stable = (candidate > 0) & (window == candidate).all(axis=0)
        first = (current == 0) & (candidate > 0)
        current = np.where(stable | first, candidate, current)
        out[t] = current
    return out


def regroup(maps, scheme):
    """Class numbers -> 1..k positions of the scheme's classes (0 stays 0)."""
    return np.asarray(scheme["lookup"], np.uint8)[maps]


def transition_counts(first, second, k):
    """Pixels going from each class (rows) to each class (columns); 0 = left out."""
    both = (first > 0) & (second > 0)
    index = (first[both].astype(int) - 1) * k + (second[both].astype(int) - 1)
    return np.bincount(index, minlength=k * k).reshape(k, k)


def rates(counts):
    """Row-normalised transition matrix. A class nobody started in stays itself."""
    totals = counts.sum(axis=1, keepdims=True)
    return np.where(totals > 0, counts / np.maximum(totals, 1), np.eye(len(counts)))


def shares(class_map, k):
    """Share of each class among observed pixels, and how many were observed."""
    found = class_map[class_map > 0].astype(int)
    counts = np.bincount(found - 1, minlength=k)
    return (counts / counts.sum() if counts.sum() else np.full(k, np.nan)), int(counts.sum())


def project(start, matrix, steps):
    return start @ np.linalg.matrix_power(matrix, steps)


def step_pairs(years, step, first, last):
    """Year pairs one step apart, both mapped, inside [first, last]."""
    return [(y, y + step) for y in years if first <= y and y + step <= last and y + step in years]


def steps_between(start, end, step):
    if (end - start) % step or end <= start:
        raise ValueError(f"year {end} is not a whole number of {step}-year steps after {start}")
    return (end - start) // step


def backtest(by_year, k, fit, checks, step, limit):
    """Fit rates on the fit years, predict the check years, compare.

    by_year: {year: (rows, columns) map of 1..k, 0 = left out}.
    Returns (rows, verdict). The verdict says whether the model missed any class
    by more than `limit` percentage points, and whether it beat "no change".
    """
    years = sorted(by_year)
    pairs = step_pairs(years, step, fit[0], fit[1])
    base = fit[1]
    if not pairs or base not in by_year:
        return [], {"measured": False, "reliable": False, "useful": False,
                    "reason": f"no mapped year pair {step} years apart inside {fit}"}
    counts = sum(transition_counts(by_year[a], by_year[b], k) for a, b in pairs)
    matrix = rates(counts)
    start, _ = shares(by_year[base], k)
    rows = []
    for check in checks:
        if check not in by_year:
            continue
        observed, pixels = shares(by_year[check], k)
        predicted = project(start, matrix, steps_between(base, check, step))
        for i in range(k):
            rows.append({"fit_years": f"{fit[0]}-{fit[1]}", "pairs": len(pairs),
                         "check_year": check, "class_index": i, "pixels": pixels,
                         "observed_share": observed[i], "markov_share": predicted[i],
                         "baseline_share": start[i],
                         "markov_error_pts": 100 * (predicted[i] - observed[i]),
                         "baseline_error_pts": 100 * (start[i] - observed[i])})
    if not rows:
        return [], {"measured": False, "reliable": False, "useful": False,
                    "reason": f"none of the check years {checks} is mapped"}
    table = pd.DataFrame(rows)
    worst = float(table["markov_error_pts"].abs().max())
    markov = float(table["markov_error_pts"].abs().mean())
    baseline = float(table["baseline_error_pts"].abs().mean())
    reliable, useful = worst <= limit, markov < baseline
    reason = (f"largest backtest miss {worst:.1f} points "
              f"({'within' if reliable else 'above'} the {limit} point limit); "
              f"mean miss {markov:.1f} points against {baseline:.1f} for 'no change'")
    return rows, {"measured": True, "reliable": reliable, "useful": useful,
                  "worst_error_pts": worst, "mean_error_pts": markov,
                  "baseline_mean_error_pts": baseline, "reason": reason}


def block_ids(shape, block_px):
    rows, columns = np.indices(shape)
    return (rows // block_px) * (shape[1] // block_px + 1) + columns // block_px


def block_bootstrap(by_year, pairs, base, k, blocks, steps, samples, seed):
    """95% intervals of projected shares, resampling spatial blocks.

    Counts are summed per block once, then blocks are drawn with replacement.
    This covers which places happened to change; not classifier bias, and not
    whether the future follows the past.
    """
    used = np.unique(blocks[by_year[base] > 0])
    position = {b: i for i, b in enumerate(used)}
    lookup = np.full(blocks.max() + 1, -1)
    lookup[used] = [position[b] for b in used]
    n = len(used)
    counts = np.zeros((n, k, k))
    for a, b in pairs:
        both = (by_year[a] > 0) & (by_year[b] > 0) & (lookup[blocks] >= 0)
        index = (lookup[blocks][both] * k * k + (by_year[a][both].astype(int) - 1) * k
                 + by_year[b][both].astype(int) - 1)
        counts += np.bincount(index, minlength=n * k * k).reshape(n, k, k)
    start = np.zeros((n, k))
    seen = by_year[base] > 0
    index = lookup[blocks][seen] * k + by_year[base][seen].astype(int) - 1
    start += np.bincount(index, minlength=n * k).reshape(n, k)
    rng = np.random.default_rng(seed)
    draws = {s: [] for s in steps}
    for _ in range(samples):
        pick = rng.integers(0, n, n)
        matrix = rates(counts[pick].sum(axis=0))
        first = start[pick].sum(axis=0)
        first = first / first.sum()
        for s in steps:
            draws[s].append(project(first, matrix, s))
    return {s: np.percentile(np.array(d), [2.5, 97.5], axis=0) for s, d in draws.items()}, n


def class_temperature(path, aoi_name):
    """Median Aug-Oct surface temperature per class (after epoch), from the thermal stage.

    Returns ({class name: °C}, reason). Reason is "" when usable.
    """
    if not path.exists():
        return None, "not measured: run 'python -m altair_post thermal' first"
    table = pd.read_csv(path)
    needed = {"area", "season", "epoch", "class", "lst_median_c"}
    if not needed <= set(table.columns):
        return None, f"not measured: {path.name} lacks columns {sorted(needed - set(table.columns))}"
    table = table[table["season"].astype(str).str.lower().str.contains("aug")
                  & (table["epoch"].astype(str).str.lower() == "after")]
    areas = list(dict.fromkeys(table["area"].astype(str)))
    if aoi_name in areas:
        table = table[table["area"].astype(str) == aoi_name]
    elif "study" in areas:  # the thermal stage names our own area "study"
        table = table[table["area"].astype(str) == "study"]
    elif len(areas) == 1:
        table = table[table["area"].astype(str) == areas[0]]
    else:
        return None, f"not measured: cannot tell which area of {areas} is the study area"
    found = {}
    for row in table.to_dict("records"):
        name = NAMES.get(str(row["class"]), str(row["class"]))
        if pd.notna(row["lst_median_c"]):
            found[name] = float(row["lst_median_c"])
    missing = [c for c in CLASSES.values() if c not in found]
    if missing:
        return None, f"not measured: no Aug-Oct after-epoch temperature for {missing}"
    return found, ""


def expected_temperature(class_shares, temperature):
    """Share-weighted class temperature: a composition effect only."""
    return float(sum(class_shares[name] * temperature[name] for name in temperature))


# ---------------------------------------------------------------- the stage

def yearly_maps(archive, model, settings):
    """P1: one class map per year with accepted Landsat scenes."""
    log = archive.log
    landsat = log[(log["sensor"] == "landsat") & log["used"].astype(bool)]
    counts = landsat.groupby(landsat["date"].str[:4].astype(int)).size()
    years, maps, scenes = [], [], []
    for year, number in counts.items():
        stack = archive.stack("landsat", (year, year))
        if stack is None:
            continue
        water = stack.water_map(settings["water_occurrence"])
        maps.append(classify(settings["primary_method"], stack.composite(), water, model,
                             settings).astype(np.uint8))
        years.append(int(year))
        scenes.append(len(stack.ids))
    return years, np.stack(maps), scenes


def epoch_masks(archive, settings):
    """P2: reclaimed land and all land, from the approved epochs."""
    if not (settings["before_epoch"] and settings["after_epoch"]):
        raise ValueError("projection needs analysis.before_epoch and after_epoch in config.yaml")
    water = {}
    for key in ("before", "after"):
        stack = archive.stack("landsat", tuple(settings[f"{key}_epoch"]))
        if stack is None:
            raise ValueError(f"no accepted Landsat scenes in the {key} epoch")
        water[key] = stack.water_map(settings["water_occurrence"])
    return {"reclaimed land": (water["before"] == 1) & (water["after"] == 0),
            "all land now": water["after"] == 0}


def analyse_area(filtered, years, mask, scheme, p, grid, raw=None):
    """Backtest and projection for one area and one class grouping.

    raw: the unfiltered yearly maps. The backtest filters the fit years again using
    only years up to the end of the fit window, so the years it is tested on cannot
    leak into the fit through the persistence filter.
    """
    k = len(scheme["classes"])
    by_year = {y: np.where(mask, regroup(m, scheme), 0) for y, m in zip(years, filtered)}
    test_by_year = dict(by_year)
    fit_end = p["backtest"]["fit"][1]
    if raw is not None:
        early = [i for i, y in enumerate(years) if y <= fit_end]
        if early:
            causal = persistence_filter(raw[early], p["persist_years"])
            for i, m in zip(early, causal):
                test_by_year[years[i]] = np.where(mask, regroup(m, scheme), 0)
    test_rows, verdict = backtest(test_by_year, k, p["backtest"]["fit"], p["backtest"]["check"],
                                  p["step_years"], p["max_backtest_error_pts"])
    base = years[-1]
    pairs = step_pairs(years, p["step_years"], years[0], base)
    counts = sum(transition_counts(by_year[a], by_year[b], k) for a, b in pairs)
    matrix = rates(counts)
    start, observed_pixels = shares(by_year[base], k)
    steps = {h: steps_between(base, h, p["step_years"]) for h in p["horizons"]}
    blocks = block_ids(mask.shape, max(round(p["block_m"] / grid.resolution), 1))
    intervals, block_count = block_bootstrap(by_year, pairs, base, k, blocks,
                                             sorted(set(steps.values())),
                                             p["bootstrap_samples"], p["seed"])
    label = "reliable" if verdict["reliable"] else "NOT RELIABLE"
    share_rows = []
    for year in years:
        found, pixels = shares(by_year[year], k)
        for i, name in enumerate(scheme["classes"]):
            share_rows.append({"year": year, "class": name, "share": found[i],
                               "ci_low": np.nan, "ci_high": np.nan, "kind": "observed",
                               "reliable": "", "pixels": pixels})
    for horizon, s in steps.items():
        predicted = project(start, matrix, s)
        low, high = intervals[s]
        for i, name in enumerate(scheme["classes"]):
            share_rows.append({"year": horizon, "class": name, "share": predicted[i],
                               "ci_low": low[i], "ci_high": high[i], "kind": "projected",
                               "reliable": label, "pixels": observed_pixels})
    transition_rows = [{"from_class": a, "to_class": b, "pixels": int(counts[i, j]),
                        "rate_per_step": matrix[i, j], "step_years": p["step_years"],
                        "fit": f"{years[0]}-{base}", "pairs": len(pairs)}
                       for i, a in enumerate(scheme["classes"])
                       for j, b in enumerate(scheme["classes"])]
    for row in test_rows:
        row["class"] = scheme["classes"][row.pop("class_index")]
    unobserved = int((mask & (by_year[base] == 0)).sum())
    return {"shares": share_rows, "transitions": transition_rows, "backtest": test_rows,
            "verdict": verdict, "pairs": pairs, "blocks": block_count,
            "masked_pixels": int(mask.sum()), "unobserved_pixels": unobserved,
            "start": dict(zip(scheme["classes"], start)),
            "projected": {h: dict(zip(scheme["classes"], project(start, matrix, s)))
                          for h, s in steps.items()},
            "intervals": {h: intervals[s] for h, s in steps.items()}}


def run_projection(config):
    archive = Archive.from_disk(config)
    settings, p = config["analysis"], config["projection"]
    model = None
    if settings["primary_method"] == "forest":
        from .analysis import train
        model = train(archive)[0]
    all_years, raw, scenes = yearly_maps(archive, model, settings)
    masks = epoch_masks(archive, settings)
    grid = make_grid(config, "landsat")

    keep = [i for i, (y, n) in enumerate(zip(all_years, scenes))
            if y >= p["first_year"] and n >= p["min_scenes_per_year"]]
    years = [all_years[i] for i in keep]
    if len(years) < 2:
        raise ValueError("projection needs at least two mapped years after first_year")
    filtered = persistence_filter(raw[keep], p["persist_years"])

    thermal_path = config["paths"]["tables"] / "satellite" / "thermal_class_summary.csv"
    log_path = config["paths"]["tables"] / "satellite" / "scene_log.csv"
    used = archive.log[(archive.log["sensor"] == "landsat") & archive.log["used"].astype(bool)]
    recorder = Recorder(config, [cache_folder(config) / "search.json", log_path,
                                 *archive.paths(list(used["scene_id"]))],
                        {"projection": p, "analysis": settings})

    path = recorder.path("maps", "projection_yearly_classes.npz")
    np.savez_compressed(path, years=np.array(all_years), scenes=np.array(scenes), classes=raw,
                        filtered_years=np.array(years), filtered=filtered,
                        reclaimed=masks["reclaimed land"], land_now=masks["all land now"],
                        grid=np.array([grid.left, grid.top, grid.resolution]),
                        crs=np.array(grid.crs))
    recorder.done(path)

    results, shares_rows, transition_rows, test_rows = {}, [], [], []
    for area, mask in masks.items():
        for scheme in SCHEMES:
            found = analyse_area(filtered, years, mask, scheme, p, grid, raw=raw[keep])
            results[(area, scheme["name"])] = found
            extra = {"area": area, "scheme": scheme["name"]}
            shares_rows += [{**extra, **r} for r in found["shares"]]
            transition_rows += [{**extra, **r} for r in found["transitions"]]
            test_rows += [{**extra, **r, "reliable": found["verdict"]["reliable"],
                           "beats_no_change": found["verdict"]["useful"]}
                          for r in found["backtest"]]

    temperature, reason = class_temperature(thermal_path, config["aoi"]["name"])
    if temperature is not None:
        recorder.inputs.append(thermal_path)
    lst_rows = temperature_rows(results, temperature, reason)

    recorder.table(pd.DataFrame(shares_rows), "tables", "satellite", "projection_shares.csv")
    recorder.table(pd.DataFrame(transition_rows), "tables", "satellite",
                   "projection_transitions.csv")
    recorder.table(pd.DataFrame(test_rows), "tables", "satellite", "projection_backtest.csv")
    recorder.table(pd.DataFrame(lst_rows), "tables", "satellite", "projection_temperature.csv")
    recorder.figure(figure(results, config), "figures", "satellite", "projection.png")
    recorder.text(summary(results, years, all_years, scenes, p, lst_rows, reason,
                          recorder.version), "tables", "satellite", "projection_summary.md")
    return recorder.written


def temperature_rows(results, temperature, reason):
    """Expected Aug-Oct surface temperature of the reclaimed land from its class mix."""
    found = results[("reclaimed land", FOUR["name"])]
    rows = []
    points = [("observed", max(int(r["year"]) for r in found["shares"]
                               if r["kind"] == "observed"), found["start"], None)]
    points += [("projected", h, v, found["intervals"][h]) for h, v in found["projected"].items()]
    for kind, year, mix, interval in points:
        row = {"area": "reclaimed land", "year": year, "kind": kind,
               "expected_lst_c": np.nan, "status": reason or "composition effect only",
               "reliable": "" if kind == "observed" else
               ("reliable" if found["verdict"]["reliable"] else "NOT RELIABLE")}
        if temperature is not None:
            row["expected_lst_c"] = expected_temperature(mix, temperature)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- figure and text

def figure(results, config):
    areas = list(dict.fromkeys(a for a, _ in results))
    fig, axes = plt.subplots(len(areas), len(SCHEMES), figsize=(12, 4.2 * len(areas)),
                             sharey=True, squeeze=False)
    for r, area in enumerate(areas):
        for c, scheme in enumerate(SCHEMES):
            ax, found = axes[r, c], results[(area, scheme["name"])]
            table = pd.DataFrame(found["shares"])
            for name in scheme["classes"]:
                colour = SCHEME_COLOURS[name]
                seen = table[(table["class"] == name) & (table["kind"] == "observed")]
                ahead = table[(table["class"] == name) & (table["kind"] == "projected")]
                ax.plot(seen["year"], 100 * seen["share"], "o-", color=colour, markersize=4,
                        label=name)
                last = seen.iloc[-1]
                ax.plot([last["year"], *ahead["year"]], [100 * last["share"], *100 * ahead["share"]],
                        "--", color=colour)
                ax.errorbar(ahead["year"], 100 * ahead["share"],
                            yerr=[100 * (ahead["share"] - ahead["ci_low"]),
                                  100 * (ahead["ci_high"] - ahead["share"])],
                            fmt="s", color=colour, markerfacecolor="white", capsize=3)
            verdict = found["verdict"]
            state = "backtest passed" if verdict["reliable"] else "NOT RELIABLE (backtest)"
            if verdict["measured"] and not verdict["useful"]:
                state += ", no better than 'no change'"
            ax.set_title(f"{area}, {scheme['name']}: {state}", fontsize=9)
            ax.set_xlabel("year (Landsat, months "
                          f"{' '.join(map(str, config['satellite']['months']))})")
            ax.grid(color="#e1e0d9", linewidth=0.6)
            ax.spines[["top", "right"]].set_visible(False)
            ax.legend(frameon=False, fontsize=7)
        axes[r, 0].set_ylabel("share of observed pixels (%)")
    fig.suptitle(f"{config['aoi']['name']}: trend projection, not a forecast "
                 "(solid = observed after a 2-year persistence filter; hollow squares = "
                 "projected, 95% block-bootstrap interval)", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    return fig


def mix_text(mix):
    return ", ".join(f"{name} {100 * value:.0f}%" for name, value in mix.items())


def summary(results, years, all_years, scenes, p, lst_rows, reason, version):
    gap = [y for y, n in zip(all_years, scenes)
           if y >= p["first_year"] and n < p["min_scenes_per_year"]]
    lines = ["# What the reclaimed land may become (trend projection, not a forecast)", "",
             f"- Code version {version}",
             f"- Years used: {years[0]} to {years[-1]} ({len(years)} years); left out for having "
             f"fewer than {p['min_scenes_per_year']} scenes: {gap or 'none'}",
             f"- Rates per {p['step_years']} years, after a {p['persist_years']}-year persistence "
             "filter (a class change counts only if it lasts)",
             "- Reclaimed land = water in the before epoch, land in the after epoch", ""]
    for (area, scheme), found in results.items():
        first = next(r for r in found["shares"] if r["kind"] == "observed")["year"]
        mix_first = {r["class"]: r["share"] for r in found["shares"]
                     if r["kind"] == "observed" and r["year"] == first}
        verdict = found["verdict"]
        lines += [f"## {area}, {scheme}", "",
                  f"- Pixels: {found['masked_pixels']} ({found['masked_pixels'] * 0.09:.0f} ha); "
                  f"not observed in {years[-1]}: {found['unobserved_pixels']}",
                  f"- {first}: {mix_text(mix_first)}",
                  f"- {years[-1]}: {mix_text(found['start'])}"]
        for horizon, mix in found["projected"].items():
            low, high = found["intervals"][horizon]
            parts = [f"{name} {100 * v:.0f}% ({100 * a:.0f} to {100 * b:.0f})"
                     for (name, v), a, b in zip(mix.items(), low, high)]
            lines.append(f"- {horizon} if trends continue: {', '.join(parts)}")
        lines += [f"- Backtest: {verdict['reason']}" if verdict["measured"]
                  else f"- Backtest: not measured ({verdict['reason']})",
                  f"- Verdict: {'reliable' if verdict['reliable'] else 'NOT RELIABLE'}"
                  + ("" if verdict["useful"] or not verdict["measured"]
                     else "; no better than assuming no change"), ""]
    lines += ["## Surface temperature of the reclaimed land from its class mix", ""]
    if reason:
        lines.append(f"- {reason}")
    else:
        for row in lst_rows:
            lines.append(f"- {row['year']} ({row['kind']}): {row['expected_lst_c']:.1f} °C "
                         f"{row['reliable']}".rstrip())
        lines.append("- Composition effect only: each class keeps today's median Aug-Oct land "
                     "surface temperature (not air temperature). Changes in how a class is "
                     "built or planted are not included.")
    lines += ["", "## Which grouping to trust", "",
              "The 3-class grouping (water, developed, vegetation) is the one to quote. The "
              "control coasts move hundreds of hectares between built-up and bare/reclaimed "
              "with no real change, so the 4-class split mostly shows classifier confusion.",
              "", "## Limits", "",
              "- It extends past trends only and knows nothing of real plans or projects.",
              "- Few independent time steps: the year pairs overlap in time, so the rates rest "
              "on about three five-year periods.",
              "- The interval resamples places (300 m blocks); it does not include classifier "
              "error, which is not measured until the validation points are labelled.",
              "- A Markov chain assumes the rates stay the same in every period.", ""]
    return "\n".join(lines)
