"""Ground transect: the team's own air readings at fixed stops, beside Landsat surface heat.

What this stage does, in plain words:
1. Read transect.csv from the run folder: one row per stop, with the air temperature and
   humidity read by hand at about 1.5 m, and optionally an IR thermometer reading of the ground.
2. Look up the Landsat surface temperature (LST) and relative heat at each stop, from the maps
   the thermal stage wrote (August to October and December, recent epoch). The same lookup as
   thermal-link: the median within point_radius_m.
3. Group the stops by site type (reclaimed, original, waterfront, vegetated) and give medians.

Air at 1.5 m and ground surface seen from space at about 10:30 are different quantities. They
are shown side by side; neither validates the other. Stops closer together than one Landsat
thermal pixel (about 100 m) share one thermal value, so they are not counted as independent.
"""

import numpy as np
import pandas as pd
from rasterio.warp import transform as warp_points

from .outputs import Recorder, markdown_table
from .thermal_link import load_maps, point_values

COLUMNS = ["time_utc", "lat", "lon", "site_type", "temp_c", "rh_pct", "surface_ir_c",
           "instrument", "note"]
NUMBERS = ["lat", "lon", "temp_c", "rh_pct", "surface_ir_c"]


def read_transect(source, config):
    """The transect table, checked. Raises ValueError with the reason for a bad file."""
    frame = pd.read_csv(source)
    missing = [c for c in COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"transect.csv is missing columns {missing}")
    if frame.empty:
        raise ValueError("transect.csv has no stops")
    for column in NUMBERS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    types = config["transect"]["site_types"]
    bad = sorted(set(frame["site_type"].dropna()) - set(types))
    if bad or frame["site_type"].isna().any():
        raise ValueError(f"site_type must be one of {types}; found {bad or 'empty'}")
    if frame[["lat", "lon"]].isna().any().any():
        raise ValueError("every stop needs lat and lon")
    frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True, format="ISO8601")
    return frame[COLUMNS].reset_index(drop=True)


def shared_pixels(xs, ys, distance_m):
    """Group number per stop: stops within distance_m of an earlier group's first stop share it."""
    groups, anchors = [], []
    for x, y in zip(xs, ys):
        for number, (ax, ay) in enumerate(anchors):
            if np.hypot(x - ax, y - ay) < distance_m:
                groups.append(number)
                break
        else:
            anchors.append((x, y))
            groups.append(len(anchors) - 1)
    return groups


def sample_stops(frame, maps, config):
    """One row per stop with the satellite values beside the hand readings."""
    xs, ys = warp_points("EPSG:4326", config["crs"], frame["lon"].tolist(), frame["lat"].tolist())
    out = frame.copy()
    out["time_utc"] = out["time_utc"].map(lambda t: t.isoformat() if pd.notna(t) else "")
    out["thermal_group"] = shared_pixels(xs, ys, config["thermal_link"]["native_thermal_m"])
    for season in ("aug_oct", "december"):
        lst, relative, note = [], [], []
        for x, y in zip(xs, ys):
            found = point_values(maps[season], x, y, config) if season in maps else None
            if found is None:
                lst.append(np.nan)
                relative.append(np.nan)
                note.append("not measured: outside the map" if season in maps
                            else "not measured: thermal map not built")
            else:
                lst.append(found["lst"])
                relative.append(found["relative"])
                note.append(None if np.isfinite(found["lst"]) else "not measured: no clear thermal pixel")
        out[f"lst_{season}_c"] = lst
        out[f"relative_heat_{season}_c"] = relative
        out[f"satellite_note_{season}"] = note
    return out


def bootstrap_median(values, samples, seed):
    rng = np.random.default_rng(seed)
    draws = rng.choice(values, size=(samples, len(values)), replace=True)
    return [float(v) for v in np.percentile(np.median(draws, axis=1), [2.5, 97.5])]


def by_site_type(stops, config):
    """Median per site type; an interval only with min_stops_for_interval stops or more."""
    rows, least = [], config["transect"]["min_stops_for_interval"]
    for site, part in stops.groupby("site_type"):
        for quantity in ["temp_c", "rh_pct", "surface_ir_c", "lst_aug_oct_c", "lst_december_c"]:
            values = part[quantity].dropna().to_numpy()
            groups = part.loc[part[quantity].notna(), "thermal_group"].nunique()
            row = {"site_type": site, "quantity": quantity, "stops": len(values),
                   "independent_thermal_values": groups if quantity.startswith("lst") else None,
                   "median": float(np.median(values)) if len(values) else None,
                   "low": np.nan, "high": np.nan, "note": None}
            if not len(values):
                row["note"] = "not measured"
            elif len(values) < least:
                row["note"] = f"fewer than {least} stops: see the stops one by one, no interval"
            else:
                row["low"], row["high"] = bootstrap_median(
                    values, config["transect"]["bootstrap_samples"], config["transect"]["seed"])
            rows.append(row)
    return pd.DataFrame(rows)


def report(run_id, stops, types, version):
    lines = [f"# Ground transect: run {run_id}", "", f"- Code version: {version}",
             f"- Stops: {len(stops)}; separate Landsat thermal pixels: {stops['thermal_group'].nunique()}",
             "- Air readings are at about 1.5 m, by hand. Landsat values are the ground surface at "
             "about 10:30 local time, a median over many days of the recent epoch. They are "
             "different quantities, shown side by side; neither validates the other.", "",
             "## Stops", ""]
    shown = stops[["time_utc", "site_type", "temp_c", "rh_pct", "surface_ir_c",
                   "lst_aug_oct_c", "lst_december_c", "thermal_group"]]
    lines += [markdown_table(shown), "", "## By site type", "", markdown_table(types)]
    return "\n".join(lines) + "\n"


def run_transect(info, config):
    """(result, files). result is None when the run has no transect.csv."""
    path = config["paths"]["runs"] / info["run_id"] / config["transect"]["file"]
    if not path.exists():
        return {"status": "not measured", "reason": "no transect.csv in the run"}, []
    stops = read_transect(path, config)
    maps = load_maps(config)
    recorder = Recorder(config, [path, *[m.path for m in maps.values()]],
                        {"transect": config["transect"], "thermal_link": config["thermal_link"]})
    stops = sample_stops(stops, maps, config)
    types = by_site_type(stops, config)
    run = info["run_id"]
    recorder.table(stops, "tables", run, "transect_stops.csv")
    recorder.table(types, "tables", run, "transect_by_type.csv")
    recorder.text(report(run, stops, types, recorder.version), "tables", run, "transect.md")
    return {"status": "measured", "reason": None, "stops": stops, "types": types}, recorder.written
