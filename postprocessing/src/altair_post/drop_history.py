"""The drop set against history, for the explorer's "The drop" page.

Three comparisons, none of which needs photos:

1. Air at the ground on drop day against past Decembers. The CanSat's steady ground
   readings (temperature, humidity, pressure) are placed inside the spread of NASA POWER
   hourly values for the same hour of the day in earlier Decembers. POWER is a grid
   cell tens of km wide: this is context ("a normal December afternoon or not"), never a
   check of the CanSat sensors.
2. The ground under the drop through the years. The yearly Landsat land-cover maps
   around the drop site: when it was sea, when it became land, what it is now, and its
   satellite surface temperature then and now.
3. The descent against the design (drawn by the explorer from telemetry.csv and
   flight.json; nothing extra is needed here).

Missing inputs give "not measured" with a reason, never a number.
"""

import base64
import json

import numpy as np
import pandas as pd

from .environment import load_power, pressure_at_site
from .contracts import NOT_MEASURED_I16
from .satellite.classify import BARE, BUILT, VEGETATION, WATER
from .satellite.grid import make_grid

CLASS_NAMES = {WATER: "water", BUILT: "built_up", BARE: "bare_reclaimed", VEGETATION: "vegetation"}

# (key, label, unit, POWER column)
QUANTITIES = [("temp_c", "Air temperature", "°C", "T2M"),
              ("rh_pct", "Humidity", "%", "RH2M"),
              ("pressure_hpa", "Pressure", "hPa", "PS")]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ---------------------------------------------------------------- the CanSat's ground air

def phase_rows(telemetry, settings):
    """Fallback when no steady window was accepted: the readings on the ground before
    carry-up, else after landing. (rows, label) or (None, None)."""
    if telemetry is None or "phase" not in telemetry:
        return None, None
    for phase, label in (("ground", "on the ground before carry-up"), ("landed", "after landing")):
        rows = telemetry[telemetry["phase"] == phase]
        if len(rows) >= settings["min_readings"]:
            return rows, label
    return None, None


def ground_air(config, run_id):
    """The CanSat's ground readings and where they came from.

    Preferred: the steady windows already chosen by the environment stage (temperature
    and humidity medians; pressure is the median inside the temperature window). If no
    window was accepted (a short ground period), the median of the readings on the ground
    is used instead and labelled "steadiness not checked".
    """
    out = {key: None for key, *_ in QUANTITIES}
    notes = {key: "not measured: no run" for key, *_ in QUANTITIES}
    when = None
    if not run_id:
        return out, notes, when
    windows_path = config["paths"]["tables"] / run_id / "environment_windows.csv"
    telemetry_path = config["paths"]["processed"] / run_id / "telemetry_clean.csv"
    windows = pd.read_csv(windows_path) if windows_path.exists() else None
    telemetry = pd.read_csv(telemetry_path) if telemetry_path.exists() else None
    if telemetry is None or telemetry.empty:
        notes = {key: "not measured: no telemetry" for key in notes}
        return out, notes, when
    picked = {}
    for key in ("temp_c", "rh_pct"):
        if windows is not None:
            chosen = windows[(windows["quantity"] == key) & (windows["status"] == "accepted")]
            if len(chosen):
                picked[key] = chosen.iloc[0]
    if "temp_c" in picked:
        row = picked["temp_c"]
        rows = telemetry[(telemetry["t_rel_s"] >= row["window_start_s"])
                         & (telemetry["t_rel_s"] <= row["window_end_s"])]
        label = f"steady window, {row['period']} (environment_windows.csv)"
    else:
        rows, where = phase_rows(telemetry, config["drop_history"])
        label = None if rows is None else f"median of {len(rows)} readings {where}; steadiness not checked"
    for key in ("temp_c", "rh_pct", "pressure_hpa"):
        sensor = "DHT11" if key == "rh_pct" else "BMP180"
        if key in picked:
            out[key] = float(picked[key]["median"])
            notes[key] = f"{sensor}, steady window, {picked[key]['period']} (environment_windows.csv)"
            continue
        values = rows[key].dropna() if rows is not None and key in rows else pd.Series(dtype=float)
        if values.empty:
            notes[key] = "not measured: no ground readings"
            continue
        out[key] = float(values.median())
        notes[key] = f"{sensor}, {label}"
    if rows is not None and len(rows):
        times = pd.to_datetime(rows["time_utc"], utc=True, errors="coerce").dropna()
        if len(times):
            when = times.iloc[len(times) // 2]
    return out, notes, when


def drop_moment(config, run_id, ground_when):
    """The time used to choose the hour of day: release, else the ground window, else none."""
    flight = read_json(config["paths"]["tables"] / run_id / "flight_result.json") if run_id else None
    if flight and flight.get("release_utc"):
        return pd.Timestamp(flight["release_utc"]), "release time"
    if ground_when is not None:
        return ground_when, "time of the ground readings"
    return None, "not measured: no time for the drop"


# ---------------------------------------------------------------- past Decembers (NASA POWER)

def percentile_rank(values, value):
    """Share of past hours below the CanSat value, 0 to 100."""
    values = np.asarray(values, float)
    return float(100 * (np.sum(values < value) + 0.5 * np.sum(values == value)) / values.size)


def past_decembers(config, run_id):
    settings = config["drop_history"]
    cansat, notes, ground_when = ground_air(config, run_id)
    moment, moment_source = drop_moment(config, run_id, ground_when)
    power, power_notes, files = load_power(config["paths"]["power"], config["aoi"]["lon"])
    base = {"months": settings["months"], "window_h": settings["window_h"],
            "moment_source": moment_source, "files": [p.name for p in files],
            "note": "NASA POWER hourly values; grid cell tens of km wide. Context, not a check "
                    "of the CanSat sensors."}
    if moment is None:
        return {**base, "status": "not measured", "reason": moment_source, "quantities": []}
    if power is None:
        return {**base, "status": "not measured",
                "reason": "no NASA POWER export in data/raw/power", "quantities": []}
    local = moment.tz_convert(config["timezone"])
    times = power["time_utc"].dt.tz_convert(config["timezone"])
    gap = ((times.dt.hour - local.hour + 12) % 24 - 12).abs()
    same = power[times.dt.month.isin(settings["months"]) & (gap <= settings["window_h"])]
    same = same[same["time_utc"].dt.date != moment.date()]   # the drop day itself is not history
    years = sorted({int(t.year) for t in same["time_utc"]})
    nearest = power.iloc[(power["time_utc"] - moment).abs().argmin()]
    day_ok = abs(nearest["time_utc"] - moment) <= pd.Timedelta(hours=settings["window_h"])
    site = config["environment"]["site_elevation_m"]
    rows = []
    for key, label, unit, column in QUANTITIES:
        row = {"key": key, "label": label, "unit": unit, "power_name": column,
               "cansat": cansat[key], "cansat_source": notes[key], "drop_day_power": None,
               "n": 0, "status": "not measured", "reason": None}
        if column not in same:
            row["reason"] = f"no {column} in the POWER export"
            rows.append(row)
            continue
        values = same[column].astype(float)
        if key == "pressure_hpa":
            if site is None:
                row["reason"] = ("POWER pressure is at its grid-cell height; set "
                                 "environment.site_elevation_m to compare")
                rows.append(row)
                continue
            if same["grid_elevation_m"].isna().all():
                row["reason"] = "the POWER export does not state its grid-cell height"
                rows.append(row)
                continue
            values = pressure_at_site(values * 10, same["T2M"].astype(float),
                                      same["grid_elevation_m"].astype(float), site)
        values = values.dropna().to_numpy()
        if values.size < settings["min_hours"]:
            row["reason"] = f"only {values.size} past hours (need {settings['min_hours']})"
            rows.append(row)
            continue
        p = np.percentile(values, [5, 25, 50, 75, 95])
        row.update({"n": int(values.size), "min": float(values.min()), "max": float(values.max()),
                    "p5": float(p[0]), "p25": float(p[1]), "p50": float(p[2]),
                    "p75": float(p[3]), "p95": float(p[4]), "status": "ok"})
        if cansat[key] is not None:
            row["rank_pct"] = percentile_rank(values, cansat[key])
        if day_ok and pd.notna(nearest.get(column)):
            value = float(nearest[column])
            if key == "pressure_hpa":
                value = float(pressure_at_site(value * 10, nearest["T2M"],
                                               nearest["grid_elevation_m"], site))
            row["drop_day_power"] = value
        rows.append(row)
    by_year = []
    for year in years:
        hours = same[same["time_utc"].dt.year == year]
        entry = {"year": int(year), "n": int(len(hours))}
        for key, _, _, column in QUANTITIES:
            values = hours[column].astype(float).dropna() if column in hours else pd.Series(dtype=float)
            if key == "pressure_hpa":
                if site is None or hours["grid_elevation_m"].isna().all() or values.empty:
                    entry[key] = None
                    continue
                values = pressure_at_site(values * 10, hours.loc[values.index, "T2M"].astype(float),
                                          hours.loc[values.index, "grid_elevation_m"].astype(float), site)
            entry[key] = float(values.median()) if len(values) else None
        by_year.append(entry)
    return {**base, "status": "ok", "reason": None, "hour_local": int(local.hour),
            "moment_utc": moment.isoformat(), "years": years, "quantities": rows,
            "by_year": by_year}


# ---------------------------------------------------------------- the ground under the drop

def drop_site(config):
    """The tower position from config.yaml (the CanSat carries no GPS), flagged when it has
    not been confirmed on site."""
    tower = config.get("tower") or {}
    if tower.get("lat") is None or tower.get("lon") is None:
        return None
    confirmed = bool(config.get("thermal_link", {}).get("tower_confirmed"))
    return {"lat": float(tower["lat"]), "lon": float(tower["lon"]),
            "source": "tower position in config.yaml" + ("" if confirmed else
                      " (not yet confirmed on site: it is the study-area centre)"),
            "confirmed": confirmed}


def site_mask(grid, x, y, radius):
    columns = np.arange(grid.width)
    rows = np.arange(grid.height)
    left, bottom, right, top = grid.bounds
    cx = left + (columns + 0.5) * grid.resolution
    cy = top - (rows + 0.5) * grid.resolution
    return (cx[None, :] - x) ** 2 + (cy[:, None] - y) ** 2 <= radius ** 2


def landing_weights(config, run_id, grid, tower_xy):
    """The CanSat has no GPS, so where it landed is unknown. The wind-drift model's landing
    spots say where it probably came down: each pixel is weighted by how many modelled
    landings fall in it. Uses the measured release height if there is one, else the
    highest modelled release (the widest area). (weights, description) or (None, None)."""
    if not run_id:
        return None, None
    path = config["paths"]["tables"] / run_id / "twin_landing_points.csv"
    if not path.exists():
        return None, None
    points = pd.read_csv(path).dropna(subset=["east_m", "north_m"])
    if points.empty:
        return None, None
    points = points[points["option"] == points["option"].iloc[0]]
    flight = read_json(config["paths"]["tables"] / run_id / "flight_result.json") or {}
    measured = (flight.get("release_height_m") or {}).get("value")
    heights = sorted(points["height_m"].unique())
    if measured is not None:
        height = min(heights, key=lambda h: abs(h - measured))
        which = f"the {height:.0f} m modelled release nearest the measured {measured:.0f} m"
    else:
        height = heights[-1]
        which = f"a {height:.0f} m release (highest modelled; no measured height)"
    chosen = points[points["height_m"] == height]
    east, north = chosen["east_m"].to_numpy(), chosen["north_m"].to_numpy()
    # The side of the tower it leaves from is unknown: repeat every landing from points
    # spread evenly round a circle of tower.release_offset_m.
    offset = (config.get("tower") or {}).get("release_offset_m")
    if offset:
        angles = np.radians(np.arange(0, 360, 45))
        east = (east[:, None] + offset * np.cos(angles)[None, :]).ravel()
        north = (north[:, None] + offset * np.sin(angles)[None, :]).ravel()
        which += f", released from any side within {offset:.0f} m of the tower centre"
    left, bottom, right, top = grid.bounds
    columns = np.floor((tower_xy[0] + east - left) / grid.resolution).astype(int)
    rows = np.floor((top - (tower_xy[1] + north)) / grid.resolution).astype(int)
    inside = (columns >= 0) & (columns < grid.width) & (rows >= 0) & (rows < grid.height)
    weights = np.zeros((grid.height, grid.width))
    np.add.at(weights, (rows[inside], columns[inside]), 1.0)
    if weights.sum() == 0:
        return None, None
    return weights, (f"where {len(chosen)} modelled landings fell for {which}, December wind "
                     f"(the CanSat has no GPS, so its landing spot is not known)")


def ground_history(config, run_id, maps):
    from rasterio.warp import transform

    radius = config["drop_history"]["site_radius_m"]
    site = drop_site(config)
    if site is None:
        return {"status": "not measured", "reason": "no tower position", "site": None}
    if "year_classes" not in maps:
        return {"status": "not measured", "reason": "no yearly land-cover maps", "site": site}
    grid = make_grid(config, "landsat")
    xs, ys = transform("EPSG:4326", config["crs"], [site["lon"]], [site["lat"]])
    weights, area = landing_weights(config, run_id, grid, (xs[0], ys[0]))
    if weights is None:
        weights = site_mask(grid, xs[0], ys[0], radius).astype(float)
        area = (f"within {radius} m of the tower (no landing model for this run; the CanSat "
                f"has no GPS, so its landing spot is not known)")
        site = {**site, "radius_m": radius}
    if not weights.any():
        return {"status": "not measured", "reason": "the drop site is outside the study area",
                "site": site}
    used = weights > 0
    years = []
    for year, scenes, classes in zip(maps["years"], maps["year_scenes"], maps["year_classes"]):
        observed = used & (classes > 0)
        total = weights[observed].sum()
        shares = {name: (float(weights[observed & (classes == code)].sum() / total) if total else None)
                  for code, name in CLASS_NAMES.items()}
        years.append({"year": int(year), "scenes": int(scenes), "pixels": int(observed.sum()),
                      "shares": shares})
    heat = {}
    for season in ("aug_oct", "december"):
        for key in ("before", "after"):
            name = f"lst_{season}_{key}"
            if name in maps:
                values, w = maps[name][used], weights[used]
                keep = np.isfinite(values)
                heat[f"{season}_{key}"] = (float(np.average(values[keep], weights=w[keep]))
                                           if keep.any() else None)
    known = [y for y in years if y["shares"]["water"] is not None]
    first_land = next((y["year"] for y in known if y["shares"]["water"] < 0.5), None)
    was_sea = bool(known) and known[0]["shares"]["water"] >= 0.5
    heat_years, heat_by_year, heat_pixels = [], [], None
    if "heat_yearly" in maps:
        index = np.flatnonzero(used.ravel())
        stack = maps["heat_yearly"].reshape(len(maps["heat_years"]), -1)[:, index]
        w = weights.ravel()[index]
        for year, values in zip(maps["heat_years"], stack):
            keep = np.isfinite(values)
            heat_years.append(int(year))
            heat_by_year.append(float(np.average(values[keep], weights=w[keep])) if keep.any() else None)
        centi = np.where(np.isfinite(stack), np.round(stack * 100), NOT_MEASURED_I16).astype("<i2")
        heat_pixels = {"index_u32": base64.b64encode(index.astype("<u4").tobytes()).decode("ascii"),
                       "values_cC_i16": base64.b64encode(centi.tobytes()).decode("ascii")}
    # For the map: how likely each 30 m pixel is as the landing spot, 0-255 (255 = most likely).
    scaled = np.round(255 * weights / weights.max()).astype(np.uint8)
    scaled[used & (scaled == 0)] = 1
    return {"status": "ok", "reason": None, "site": site, "area": area,
            "weights_u8": base64.b64encode(scaled.tobytes()).decode("ascii"),
            "shape": [int(grid.height), int(grid.width)],
            "pixels": int(used.sum()), "years": years, "heat_c": heat,
            "heat_years": heat_years, "heat_by_year_c": heat_by_year, "heat_pixels": heat_pixels,
            "was_sea_first_year": was_sea, "first_mostly_land_year": first_land,
            "note": "Landsat 30 m land cover each August-October, weighted by how likely the "
                    "CanSat landed in each pixel; surface temperature is the ground at about "
                    "10:30, not the air."}


def descent_references(config):
    """Design descent speeds to draw beside the measured fall (they disagree; all shown)."""
    low, high = config["requirements"]["pdr_descent_ms"]
    refs = [{"label": "PDR requirement", "low": low, "high": high}]
    for r in config.get("twin", {}).get("descent", {}).get("reference_speeds", []):
        if "range_ms" in r:
            refs.append({"label": r["source"], "low": r["range_ms"][0], "high": r["range_ms"][1]})
        elif "speed_ms" in r:
            refs.append({"label": r["source"], "low": r["speed_ms"], "high": r["speed_ms"]})
    return refs


def write_drop_history(out, config, run_id, maps, folder):
    data = {"past_decembers": past_decembers(config, run_id),
            "ground": ground_history(config, run_id, maps),
            "descent_references": descent_references(config),
            "plot_margin_s": config.get("twin", {}).get("descent", {}).get("plot_margin_s")}
    out.json(f"{folder}/drop_history.json", data)
    return data
