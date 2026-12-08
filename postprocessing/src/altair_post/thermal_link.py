"""The CanSat drop beside the satellite surface temperature of the same place.

What this stage does, in plain words:
1. Find where the drop is on the satellite grid. In order of preference:
   a. the ground footprint of georeferenced drop photos,
   b. the landing point from the GPS,
   c. the tower position, only once it is confirmed on site,
   otherwise "not measured: no position".
2. Look up the Landsat land surface temperature (LST) there, from the maps the
   thermal stage wrote: the August to October median and the December median of
   the recent epoch, and "relative heat" (LST minus open water in the same scene).
   Under a photo footprint, it does this for each surface class the CanSat saw.
3. Put the CanSat's own ground air temperature and the NASA POWER air temperature
   beside it, as context.

The CanSat temperature is AIR inside the can (BMP180). Landsat LST is the SURFACE,
seen from space at about 10:30 local time, as a median over many past days. They
are different quantities: nothing here validates one with the other.
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap
from rasterio.warp import transform as warp_points

from .contracts import CLASS_COLOURS, CLASS_IDS
from .outputs import Recorder, markdown_table

TITLE = "land surface temperature, not air temperature"
NAMES = {v: k for k, v in CLASS_IDS.items()}
COLUMNS = ["place", "source_of_position", "class", "lst_aug_oct_c", "lst_december_c",
           "relative_heat_c", "thermal_pixels", "cansat_air_c", "power_air_c", "note"]


# ---------------------------------------------------------------- satellite maps

class LstMap:
    """One thermal-stage map: LST, relative heat and classes on a 30 m grid."""

    def __init__(self, path):
        data = np.load(path)
        self.path = path
        self.lst = data["lst_c"]
        self.relative = data["relative_c"]
        self.classes = data["classes"]
        self.left, self.bottom, self.right, self.top = [float(v) for v in data["bounds_utm"]]
        self.resolution = float(data["resolution_m"])
        self.crs = str(data["crs"])

    def cell(self, x, y):
        """(row, column) of the pixel holding a point, or None outside the map."""
        column = math.floor((x - self.left) / self.resolution)
        row = math.floor((self.top - y) / self.resolution)
        rows, columns = self.lst.shape
        if 0 <= row < rows and 0 <= column < columns:
            return row, column
        return None

    def centres(self):
        rows, columns = self.lst.shape
        xs = self.left + (np.arange(columns) + 0.5) * self.resolution
        ys = self.top - (np.arange(rows) + 0.5) * self.resolution
        return np.meshgrid(xs, ys)


def load_maps(config):
    """{season: LstMap} for the seasons whose files exist."""
    found = {}
    for season, name in config["thermal_link"]["seasons"].items():
        path = config["paths"]["maps"] / name
        if path.exists():
            found[season] = LstMap(path)
    return found


def independent(pixel_count, config, resolution):
    """How many separate thermal measurements a set of 30 m pixels holds (at least 1).

    Landsat thermal pixels are about 100 m wide and delivered on a 30 m grid, so
    about 11 neighbouring 30 m values come from the same measurement.
    """
    if pixel_count == 0:
        return 0
    native = config["thermal_link"]["native_thermal_m"]
    return max(1, math.ceil(pixel_count * resolution ** 2 / native ** 2))


# ---------------------------------------------------------------- where the drop is

def landing_fix(table, flight):
    """Last GPS position after landing; with no landing, the last fix of the run."""
    fixed = table.dropna(subset=["lat", "lon"])
    if fixed.empty:
        return None
    if flight and flight.get("detected") and "phase" in table:
        landed = fixed[fixed["phase"] == "landed"]
        if not landed.empty:
            last = landed.iloc[-1]
            return {"lat": float(last["lat"]), "lon": float(last["lon"]),
                    "source": "GPS after landing"}
    last = fixed.iloc[-1]
    return {"lat": float(last["lat"]), "lon": float(last["lon"]),
            "source": "last GPS fix of the run (no landing detected)"}


def find_position(table, flight, scales_result, config):
    """Footprints, a point, or a reason why there is none."""
    patches = [p for p in (scales_result or {}).get("patches", []) if p.get("levels")]
    if patches:
        return {"kind": "footprints", "patches": patches,
                "source": "georeferenced drop photos"}
    fix = landing_fix(table, flight)
    if fix:
        return {"kind": "point", **fix}
    tower = config.get("tower") or {}
    if tower.get("lat") is not None and tower.get("lon") is not None:
        if config["thermal_link"]["tower_confirmed"]:
            return {"kind": "point", "lat": tower["lat"], "lon": tower["lon"],
                    "source": "tower position (confirmed on site)"}
        return {"kind": None, "reason": "no georeferenced photo, no GPS fix, and the tower "
                "position in config.yaml is the study-area centre, not yet confirmed on site "
                "(thermal_link.tower_confirmed)"}
    return {"kind": None, "reason": "no georeferenced photo, no GPS fix and no tower position"}


# ---------------------------------------------------------------- LST at a place

def point_values(lst_map, x, y, config):
    """Median LST and relative heat within point_radius_m of a point."""
    if lst_map.cell(x, y) is None:
        return None
    xs, ys = lst_map.centres()
    near = np.hypot(xs - x, ys - y) <= config["thermal_link"]["point_radius_m"]
    if not near.any():  # radius smaller than a pixel: use the pixel itself
        near = np.zeros(lst_map.lst.shape, bool)
        near[lst_map.cell(x, y)] = True
    lst = lst_map.lst[near]
    ok = np.isfinite(lst)
    if not ok.any():
        return {"lst": np.nan, "relative": np.nan, "pixels": 0,
                "satellite_class": int(lst_map.classes[lst_map.cell(x, y)])}
    relative = lst_map.relative[near][ok]
    return {"lst": float(np.median(lst[ok])),
            "relative": float(np.nanmedian(relative)) if np.isfinite(relative).any() else np.nan,
            "pixels": int(ok.sum()),
            "satellite_class": int(lst_map.classes[lst_map.cell(x, y)])}


def class_values(lst_map, level):
    """LST under each CanSat class of one georeferenced footprint.

    level: (fractions per class, covered, transform) from scales, at the finest
    resolution. Each covered fine cell takes its majority class and the LST of the
    satellite pixel it falls in. Returns {class name: (lst list, relative list, pixel set)}.
    """
    stack, covered, transform = level
    rows, columns = np.nonzero(covered)
    majority = stack.argmax(axis=0)[rows, columns] + 1
    xs, ys = transform @ (columns + 0.5, rows + 0.5)
    found = {}
    for x, y, value in zip(np.asarray(xs), np.asarray(ys), majority):
        cell = lst_map.cell(x, y)
        if cell is None:
            continue
        entry = found.setdefault(NAMES[int(value)], ([], [], set()))
        entry[0].append(lst_map.lst[cell])
        entry[1].append(lst_map.relative[cell])
        entry[2].add(cell)
    return found


def median_finite(values):
    values = np.asarray(values, float)
    values = values[np.isfinite(values)]
    return float(np.median(values)) if values.size else np.nan


# ---------------------------------------------------------------- context (air)

def cansat_air(table, flight, info, config):
    """CanSat ground air temperature after landing: (value, note)."""
    windows = config["paths"]["tables"] / info["run_id"] / "environment_windows.csv"
    if windows.exists():
        frame = pd.read_csv(windows)
        picked = frame[(frame["quantity"] == "temp_c") & (frame["status"] == "accepted")
                       & frame["period"].astype(str).str.contains("after")]
        if len(picked):
            return float(picked.iloc[0]["median"]), ("BMP180 air inside the can, steady window "
                                                    "after landing (environment_windows.csv)")
    if not (flight and flight.get("detected")):
        return np.nan, "not measured: no landing detected"
    landed = table.loc[table["phase"] == "landed", "temp_c"].dropna()
    if landed.empty:
        return np.nan, "not measured: no temperature after landing"
    return float(landed.median()), ("BMP180 air inside the can, median after landing; "
                                    "steadiness not checked")


def power_air(table, flight, config):
    """NASA POWER 2 m air temperature at the landing hour (or mid-run): (value, note)."""
    from .environment import load_power

    power, _, _ = load_power(config["paths"]["power"], config["aoi"]["lon"])
    if power is None or "T2M" not in power or table["time_utc"].isna().all():
        return np.nan, "not measured: no NASA POWER export covering this run"
    if flight and flight.get("landing_utc"):
        when, moment = pd.Timestamp(flight["landing_utc"]), "landing"
    else:
        times = table["time_utc"].dropna()
        when, moment = times.min() + (times.max() - times.min()) / 2, "middle of the run, no landing"
    nearest = power.iloc[(power["time_utc"] - when).abs().argmin()]
    if abs(nearest["time_utc"] - when) > pd.Timedelta(hours=config["thermal_link"]["power_max_gap_h"]):
        return np.nan, "not measured: no NASA POWER hour near the drop"
    return float(nearest["T2M"]), (f"NASA POWER T2M at {nearest['time_utc']:%Y-%m-%d %H:%M} UTC "
                                   f"({moment}); grid cell tens of km wide")


# ---------------------------------------------------------------- table

def link_rows(position, maps, air, power, config):
    """One row per place (point) or per CanSat class (footprints)."""
    base = {"cansat_air_c": air[0], "power_air_c": power[0]}
    if position["kind"] is None:
        return [{"place": "drop", "source_of_position": "none", "class": "",
                 **base, "note": f"not measured: {position['reason']}"}]
    if not maps:
        return [{"place": "drop", "source_of_position": position["source"], "class": "",
                 **base, "note": "not measured: no thermal maps; run 'python -m altair_post thermal'"}]
    rows = []
    if position["kind"] == "point":
        some = next(iter(maps.values()))
        xs, ys = warp_points("EPSG:4326", some.crs, [position["lon"]], [position["lat"]])
        values = {s: point_values(m, xs[0], ys[0], config) for s, m in maps.items()}
        if all(v is None for v in values.values()):
            return [{"place": "drop", "source_of_position": position["source"], "class": "",
                     **base, "note": "not measured: the position is outside the satellite "
                     "study area"}]
        summer = values.get("aug_oct") or {}
        winter = values.get("december") or {}
        satellite_class = summer.get("satellite_class", winter.get("satellite_class", 0))
        pixels = summer.get("pixels", 0)
        rows.append({"place": f"point {position['lat']:.5f}, {position['lon']:.5f}",
                     "source_of_position": position["source"],
                     "class": f"satellite: {NAMES.get(satellite_class, 'not observed')}",
                     "lst_aug_oct_c": summer.get("lst", np.nan),
                     "lst_december_c": winter.get("lst", np.nan),
                     "relative_heat_c": summer.get("relative", np.nan),
                     "thermal_pixels": independent(pixels, config, some.resolution), **base,
                     "note": f"median of {pixels} LST pixels of 30 m within "
                             f"{config['thermal_link']['point_radius_m']} m"})
        return rows
    for patch in position["patches"]:
        finest = min(patch["levels"])
        per_season = {s: class_values(m, patch["levels"][finest]) for s, m in maps.items()}
        names = sorted({n for found in per_season.values() for n in found})
        if not names:
            rows.append({"place": patch["file"], "source_of_position": position["source"],
                         "class": "", **base,
                         "note": "not measured: the footprint is outside the satellite study area"})
            continue
        for name in names:
            summer = per_season.get("aug_oct", {}).get(name, ([], [], set()))
            winter = per_season.get("december", {}).get(name, ([], [], set()))
            count = len(summer[2] or winter[2])
            resolution = next(iter(maps.values())).resolution
            rows.append({"place": patch["file"], "source_of_position": position["source"],
                         "class": f"CanSat: {name}",
                         "lst_aug_oct_c": median_finite(summer[0]),
                         "lst_december_c": median_finite(winter[0]),
                         "relative_heat_c": median_finite(summer[1]),
                         "thermal_pixels": independent(count, config, resolution), **base,
                         "note": f"{count} LST pixels of 30 m under this class; values of "
                                 "different classes often come from the same thermal pixels"})
    return rows


# ---------------------------------------------------------------- figure and text

def crop(lst_map, x, y, half):
    """LST around a point, and its extent in metres."""
    c0 = max(math.floor((x - half - lst_map.left) / lst_map.resolution), 0)
    c1 = min(math.ceil((x + half - lst_map.left) / lst_map.resolution), lst_map.lst.shape[1])
    r0 = max(math.floor((lst_map.top - (y + half)) / lst_map.resolution), 0)
    r1 = min(math.ceil((lst_map.top - (y - half)) / lst_map.resolution), lst_map.lst.shape[0])
    extent = (lst_map.left + c0 * lst_map.resolution, lst_map.left + c1 * lst_map.resolution,
              lst_map.top - r1 * lst_map.resolution, lst_map.top - r0 * lst_map.resolution)
    return lst_map.lst[r0:r1, c0:c1], extent


def scale_bar(ax, extent):
    left, right, bottom, _ = extent
    length = max(round((right - left) / 4, -1), 10)
    ax.plot([left + 10, left + 10 + length], [bottom + 10] * 2, color="black", linewidth=3)
    ax.set_xlabel(f"scale bar {length:.0f} m; {TITLE}", fontsize=8)
    ax.set_xticks([])
    ax.set_yticks([])


def link_figure(position, maps, config):
    lst_map = maps.get("aug_oct") or next(iter(maps.values()))
    season = "Aug to Oct" if "aug_oct" in maps else "December"
    half = config["thermal_link"]["crop_half_m"]
    if position["kind"] == "point":
        xs, ys = warp_points("EPSG:4326", lst_map.crs, [position["lon"]], [position["lat"]])
        part, extent = crop(lst_map, xs[0], ys[0], half)
        fig, ax = plt.subplots(figsize=(6, 5.2))
        shown = ax.imshow(part, extent=extent, cmap="magma", interpolation="nearest")
        ax.plot(xs[0], ys[0], marker="x", color="#56b4e9", markersize=12, mew=3)
        ax.set_title(f"{position['source']}\nLandsat {season} median, recent epoch", fontsize=9)
        fig.colorbar(shown, ax=ax, shrink=0.8, label="°C")
        scale_bar(ax, extent)
    else:
        patches = position["patches"]
        fig, axes = plt.subplots(len(patches), 2, figsize=(10, 4.6 * len(patches)), squeeze=False)
        colours = ListedColormap(["white", *[CLASS_COLOURS[n] for n in CLASS_IDS]])
        for (left_ax, right_ax), patch in zip(axes, patches):
            left, bottom, right, top = patch["bounds"]
            extent = (left, right, bottom, top)
            left_ax.imshow(patch["classes"] if patch["classes"].shape else np.zeros((1, 1)),
                           extent=extent, cmap=colours, vmin=0, vmax=len(CLASS_IDS),
                           interpolation="nearest")
            left_ax.set_title(f"CanSat classes, {patch['file']}", fontsize=9)
            scale_bar(left_ax, extent)
            centre_x, centre_y = (left + right) / 2, (bottom + top) / 2
            part, lst_extent = crop(lst_map, centre_x, centre_y, max(right - left, top - bottom) / 2 + 60)
            shown = right_ax.imshow(part, extent=lst_extent, cmap="magma", interpolation="nearest")
            right_ax.plot([left, right, right, left, left], [bottom, bottom, top, top, bottom],
                          color="#56b4e9", linewidth=1.5)
            right_ax.set_title(f"Landsat {season} median LST, footprint outlined", fontsize=9)
            fig.colorbar(shown, ax=right_ax, shrink=0.8, label="°C")
            scale_bar(right_ax, lst_extent)
    fig.suptitle(f"The drop place in Landsat {TITLE}", fontsize=10)
    return fig


def shown(value, note):
    if np.isfinite(value):
        return f"{value:.1f} °C ({note})"
    return note if note.startswith("not measured") else f"not measured ({note})"


def summary_text(run_id, frame, position, air, power, version):
    lines = [f"# CanSat drop and satellite surface temperature: run {run_id}", "",
             f"- Code version {version}",
             f"- Position from: {position.get('source') or 'none'}"
             + (f" ({position['reason']})" if position.get("reason") else ""),
             f"- CanSat ground air temperature: {shown(*air)}",
             f"- NASA POWER air temperature: {shown(*power)}", "",
             "## Values", "", markdown_table(frame.astype(object).fillna(np.nan), 1), "",
             "## How to read this", "",
             "- Landsat LST is the temperature of the ground surface at about 10:30 local time, "
             "the median of many past days (recent epoch). The CanSat and NASA POWER give AIR "
             "temperature on the drop day. They are different quantities measured at different "
             "times: they are shown side by side, and neither checks the other.",
             "- thermal_pixels counts separate thermal measurements. Landsat thermal pixels are "
             "about 100 m wide (60 m for Landsat 7, 120 m for Landsat 5), delivered on a 30 m "
             "grid. Under one drop photo, different CanSat classes often share the same few "
             "thermal pixels, so their LST values cannot be told apart reliably.",
             "- Relative heat is LST minus open water in the same scene: it removes part of the "
             "difference between hot and mild days.",
             "- The CanSat shows present-day surfaces only. It does not measure change.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- stage

def run_thermal_link(table, info, flight, scales_result, config):
    """Returns (result, files written). Never raises for missing inputs."""
    maps = load_maps(config)
    position = find_position(table, flight, scales_result, config)
    air = cansat_air(table, flight, info, config)
    power = power_air(table, flight, config)
    frame = pd.DataFrame(link_rows(position, maps, air, power, config)).reindex(columns=COLUMNS)
    run = info["run_id"]
    recorder = Recorder(config, [*info["inputs"], *(m.path for m in maps.values())],
                        {"thermal_link": config["thermal_link"], "tower": config.get("tower")})
    recorder.table(frame, "tables", run, "thermal_link.csv")
    recorder.text(summary_text(run, frame, position, air, power, recorder.version),
                  "tables", run, "thermal_link.md")
    measured = position["kind"] is not None and maps and frame["lst_aug_oct_c"].notna().any()
    if measured:
        recorder.figure(link_figure(position, maps, config), "figures", run, "thermal_link.png")
    reason = None if measured else frame["note"].iloc[0]
    return {"table": frame, "position": position.get("source"), "reason": reason}, recorder.written
