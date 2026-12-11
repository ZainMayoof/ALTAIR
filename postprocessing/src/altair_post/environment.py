"""Temperature, humidity and pressure, ground baselines and NASA POWER context."""

import json
import math
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import G, R_D
from .outputs import Recorder, markdown_table

QUANTITIES = [("temp_c", "temperature (°C)", "#b0604a"),
              ("rh_pct", "humidity (% RH)", "#2e8577"),
              ("pressure_hpa", "pressure (hPa)", "#1d5d90")]


def load_power(folder, longitude):
    """Read NASA POWER hourly CSV exports. Returns (table, notes, files).

    Times are converted to UTC only if the file says whether it uses UTC or LST.
    """
    files = sorted(folder.glob("*.csv")) if folder.is_dir() else []
    frames, notes = [], []
    elevation = None
    for path in files:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        end = next((i for i, line in enumerate(lines) if "-END HEADER-" in line), None)
        if end is None:
            notes.append(f"{path.name}: not a POWER export (no header end), skipped")
            continue
        header = "\n".join(lines[:end])
        found = re.search(r"region\s*=\s*(-?[\d.]+)\s*met", header)
        elevation = float(found.group(1)) if found else elevation
        frame = pd.read_csv(path, skiprows=end + 1).replace(-999, np.nan)
        times = pd.to_datetime(dict(year=frame["YEAR"], month=frame["MO"], day=frame["DY"],
                                    hour=frame["HR"]))
        if re.search(r"\bUTC\b", header):
            standard, offset = "UTC", 0.0
        elif re.search(r"\bLST\b", header):
            standard, offset = "LST", longitude / 15.0
        else:
            notes.append(f"{path.name}: header does not say UTC or LST, skipped")
            continue
        notes.append(f"{path.name}: times recorded as {standard}")
        frame["time_utc"] = (times - pd.to_timedelta(offset, "h")).dt.tz_localize("UTC")
        frame["grid_elevation_m"] = elevation
        frames.append(frame)
    table = pd.concat(frames).sort_values("time_utc") if frames else None
    return table, notes, files


def pressure_at_site(power_hpa, temp_c, grid_m, site_m):
    return power_hpa * np.exp(-G * (site_m - grid_m) / (R_D * (temp_c + 273.15)))


def power_context(table, power, config):
    """POWER values at the run time. Context only: the grid cell is tens of km wide."""
    if power is None or table["time_utc"].isna().all():
        return None
    middle = table["time_utc"].min() + (table["time_utc"].max() - table["time_utc"].min()) / 2
    nearest = power.iloc[(power["time_utc"] - middle).abs().argmin()]
    if abs(nearest["time_utc"] - middle) > pd.Timedelta("1h"):
        return None
    days = config["environment"]["rain_days"]
    recent = power[(power["time_utc"] > middle - pd.Timedelta(days=days))
                   & (power["time_utc"] <= middle)]
    out = {"time_utc": nearest["time_utc"].isoformat(), "temp_c": nearest.get("T2M"),
           "rh_pct": nearest.get("RH2M"), "wind_ms": nearest.get("WS10M"),
           "sun_wm2": nearest.get("ALLSKY_SFC_SW_DWN"), "pressure_hpa_site": None,
           "rain_mm": None}
    if "PRECTOTCORR" in recent and len(recent) >= 0.9 * 24 * days:
        out["rain_mm"] = float(recent["PRECTOTCORR"].sum())
    site = config["environment"]["site_elevation_m"]
    if site is not None and pd.notna(nearest.get("grid_elevation_m")) and "PS" in nearest:
        out["pressure_hpa_site"] = float(pressure_at_site(
            nearest["PS"] * 10, nearest["T2M"], nearest["grid_elevation_m"], site))
    return out


def baselines(table, flight, config):
    """Median ground readings before and after (whole run if no drop)."""
    window = config["flight"]["ground_window_s"]
    t = table["t_rel_s"]
    if flight["detected"]:
        start = flight.get("carry_up_t_s") or flight["release_t_s"]
        landing = flight["landing_t_s"] + config["flight"]["landed_settle_s"]
        parts = {"ground before": (t <= start) & (t >= start - window),
                 "ground after": (t >= landing) & (t <= landing + window)}
    elif t.notna().any():
        parts = {f"first {window:.0f} s": t <= window,
                 f"last {window:.0f} s": t >= t.max() - window}
    else:
        parts = {"whole run": table.index == table.index}
    rows = []
    for name, mask in parts.items():
        for column, label, _ in QUANTITIES:
            values = table.loc[mask, column].dropna()
            rows.append({"period": name, "quantity": label,
                         "median": float(values.median()) if len(values) else np.nan,
                         "spread (std)": float(values.std()) if len(values) > 1 else np.nan,
                         "readings": len(values)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- ground windows (T and RH)
#
# Temperature and humidity are trusted only from a "steady window": a stretch of
# window_s seconds, after a settle time, in which the readings had stopped changing.
# Pressure does not use this: it keeps the 3 s settle in flight.py.

SENSORS = {"temp_c": "BMP180", "rh_pct": "DHT11"}
GROUND_QUANTITIES = ["temp_c", "rh_pct"]


def slope_per_min(t, values):
    """Least-squares slope of values against time, per minute."""
    return float(np.polyfit(t, values, 1)[0] * 60.0)


def window_starts(first, last, settings, backwards):
    """Start times of the candidate windows inside [first, last]."""
    length, step = settings["window_s"], settings["step_s"]
    if last - first < length:
        return []
    count = int(np.floor((last - first - length) / step)) + 1
    starts = [first + i * step for i in range(count)]
    if backwards:  # latest window first, ending at `last`
        starts = [last - length - i * step for i in range(count)]
    return starts


def find_window(t, values, first, last, quantity, settings, backwards=False):
    """First steady window of one quantity inside [first, last].

    Returns a dict with status: accepted, not steady, too few readings or not measured.
    """
    inside = (t >= first) & (t <= last) & np.isfinite(values)
    base = {"status": "not measured", "reason": "no readings in this period",
            "window_start_s": np.nan, "window_end_s": np.nan, "median": np.nan, "std": np.nan,
            "slope_per_min": np.nan, "readings": int(inside.sum())}
    if not inside.any():
        return base
    limit = settings["steady_limit_per_min"][quantity]
    most, smallest = 0, None
    for start in window_starts(first, last, settings, backwards):
        pick = (t >= start) & (t <= start + settings["window_s"]) & np.isfinite(values)
        count = int(pick.sum())
        most = max(most, count)
        if count < settings["min_readings"]:
            continue
        slope = slope_per_min(t[pick], values[pick])
        if smallest is None or abs(slope) < abs(smallest):
            smallest = slope
        if abs(slope) < limit:
            return {"status": "accepted", "reason": "",
                    "window_start_s": float(start),
                    "window_end_s": float(start + settings["window_s"]),
                    "median": float(np.median(values[pick])),
                    "std": float(np.std(values[pick], ddof=1)),
                    "slope_per_min": slope, "readings": count}
    if smallest is None:
        return {**base, "status": "too few readings",
                "reason": f"at most {most} readings in a {settings['window_s']:g} s window; "
                          f"need {settings['min_readings']}"}
    return {**base, "status": "not steady", "slope_per_min": smallest,
            "reason": f"smallest slope {abs(smallest):.2f} per min is not below the limit "
                      f"{limit:g} per min"}


def heating_check(t, temperature, first, last, settings):
    """Straight line over the whole search period after landing.

    Returns (flagged, slope per minute, total rise in degC); None values if too few readings.
    """
    pick = (t >= first) & (t <= last) & np.isfinite(temperature)
    if pick.sum() < 2 or np.ptp(t[pick]) == 0:
        return False, None, None
    slope = slope_per_min(t[pick], temperature[pick])
    rise = slope * np.ptp(t[pick]) / 60.0
    return slope > settings["heating_limit_c_per_min"], slope, rise


HEATING_REASON = ("temperature rising steadily after landing, likely the enclosure warming "
                  "in the sun")


def ground_periods(table, flight, settings):
    """The periods searched for steady windows: (name, first s, last s, backwards, settle)."""
    t = table["t_rel_s"]
    if flight.get("detected"):
        top = flight.get("carry_up_t_s") or flight["release_t_s"]
        landing = flight["landing_t_s"]
        return [("before release", max(top - settings["search_s"], float(t.min())), top, True, 0.0),
                ("after landing", landing + settings["settle_s"],
                 landing + settings["search_s"], False, settings["settle_s"])]
    if t.notna().any():
        start, end = float(t.min()), float(t.max())
        return [("first period", start, min(start + settings["search_s"], end), False, 0.0),
                ("last period", max(end - settings["search_s"], start), end, True, 0.0)]
    return []


def ground_windows(table, flight, config):
    """One row per period and quantity (temperature and humidity only)."""
    settings = config["environment"]["ground_window"]
    t = table["t_rel_s"].to_numpy(dtype=float)
    rows = []
    for name, first, last, backwards, settle in ground_periods(table, flight, settings):
        for quantity in GROUND_QUANTITIES:
            values = table[quantity].to_numpy(dtype=float)
            found = find_window(t, values, first, last, quantity, settings, backwards)
            flags, rise = "", np.nan
            if quantity == "temp_c" and name == "after landing":
                hot, _, total = heating_check(t, values, first, last, settings)
                rise = np.nan if total is None else total
                if hot:
                    flags = "heating"
                    if found["status"] == "accepted":
                        found["reason"] = f"warning: {HEATING_REASON}"
                    elif found["status"] == "not steady":
                        found["reason"] = f"{HEATING_REASON}; {found['reason']}"
            rows.append({"period": name, "quantity": quantity, "sensor": SENSORS[quantity],
                         "status": found["status"], "reason": found["reason"], "flags": flags,
                         "window_start_s": found["window_start_s"],
                         "window_end_s": found["window_end_s"], "median": found["median"],
                         "std": found["std"], "slope_per_min": found["slope_per_min"],
                         "readings": found["readings"], "settle_s": settle,
                         "search_rise_c": rise})
    rows += dew_point_rows(rows)
    return pd.DataFrame(rows, columns=WINDOW_COLUMNS)


def dew_point(temp_c, rh_pct):
    """Magnus formula (Alduchov and Eskridge 1996 constants), in °C."""
    a, b = 17.625, 243.04
    gamma = math.log(rh_pct / 100.0) + a * temp_c / (b + temp_c)
    return b * gamma / (a - gamma)


def dew_point_rows(rows):
    """Dew point of each still period, from its temperature and humidity medians only."""
    out = []
    for period in dict.fromkeys(r["period"] for r in rows):
        found = {r["quantity"]: r for r in rows if r["period"] == period}
        t, h = found.get("temp_c"), found.get("rh_pct")
        row = {"period": period, "quantity": "dew_point_c", "sensor": "derived (Magnus) from BMP180 and DHT11",
               "status": "not measured", "reason": "", "flags": "", "window_start_s": np.nan,
               "window_end_s": np.nan, "median": np.nan, "std": np.nan, "slope_per_min": np.nan,
               "readings": 0, "settle_s": np.nan, "search_rise_c": np.nan}
        if t and h and t["status"] == "accepted" and h["status"] == "accepted" and h["median"] > 0:
            row.update(status="accepted", median=dew_point(t["median"], h["median"]),
                       reason="from the still-period medians of temperature and humidity")
        else:
            row["reason"] = "needs accepted temperature and humidity windows"
        out.append(row)
    return out


def load_settle_result(config):
    """The last settle-test result (tables/settle_test.json), or None."""
    path = config["paths"]["tables"] / "settle_test.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def air_profile_decision(flight, config):
    """Whether a raw air-against-height trace may be shown for the descent.

    Only when the bench test measured the temperature time constant and it is shorter than a
    third of the measured descent: otherwise the trace would mostly show the sensor catching up.
    """
    out = {"allowed": False, "reason": None, "tau_s": None, "descent_s": None}
    if not flight or not flight.get("detected") or flight.get("release_t_s") is None:
        out["reason"] = "no descent detected"
        return out
    out["descent_s"] = float(flight["landing_t_s"] - flight["release_t_s"])
    settle = load_settle_result(config)
    tau = ((settle or {}).get("quantities", {}).get("temp_c") or {}).get("tau_s")
    if tau is None:
        out["reason"] = "the thermometer's time constant is not measured (run settle-test on a bench recording)"
        return out
    out["tau_s"] = float(tau)
    if tau >= out["descent_s"] / 3:
        out["reason"] = (f"the thermometer needs about {tau:.0f} s to respond, not short against the "
                         f"{out['descent_s']:.0f} s descent (limit: a third of it)")
        return out
    out.update(allowed=True, reason=f"time constant {tau:.1f} s is under a third of the {out['descent_s']:.0f} s descent")
    return out


def air_profile_figure(table, info, flight):
    part = table[table["phase"] == "descent"].dropna(subset=["height_m"])
    fig, axes = plt.subplots(1, 2, figsize=(7, 4), sharey=True)
    for ax, (column, label, colour) in zip(axes, [("temp_c", "temperature in the can (°C)", "#d55e00"),
                                                  ("rh_pct", "relative humidity (%)", "#0072b2")]):
        if part[column].notna().any():
            ax.plot(part[column], part["height_m"], "o-", color=colour, markersize=3, linewidth=0.8)
        else:
            ax.text(0.5, 0.5, "not measured", ha="center", transform=ax.transAxes)
        ax.set_xlabel(label)
    axes[0].set_ylabel("height above landing point (m)")
    fig.suptitle(f"Run {info['run_id']}: raw readings during the descent (includes sensor lag)", fontsize=10)
    fig.tight_layout()
    return fig


WINDOW_COLUMNS = ["period", "quantity", "sensor", "status", "reason", "flags", "window_start_s",
                  "window_end_s", "median", "std", "slope_per_min", "readings", "settle_s",
                  "search_rise_c"]
COMPARISON_COLUMNS = ["comparison", "quantity", "cansat_value", "other_value", "difference",
                      "tolerance", "verdict", "reason"]
REFERENCE_KEYS = {"temp_c": ("reference_temperature_c", "reference_accuracy_temp_c",
                             "bmp180_temp_c"),
                  "rh_pct": ("reference_rh_pct", "reference_accuracy_rh_pct", "dht11_rh_pct")}
LOCATIONS = {"launch": "before release", "landing": "after landing"}


def window_utc(table, seconds):
    """UTC time of a t_rel_s value, or None if the run has no clock."""
    if not table["time_utc"].notna().any() or not np.isfinite(seconds):
        return None
    origin = (table["time_utc"] - pd.to_timedelta(table["t_rel_s"], "s")).min()
    return origin + pd.to_timedelta(seconds, "s")


def combined(*accuracies):
    """Square root of the sum of squares; None if any accuracy is not set."""
    if any(a is None for a in accuracies):
        return None
    return float(np.sqrt(sum(float(a) ** 2 for a in accuracies)))


def reference_comparison(windows, table, log, config, quantity):
    value_key, accuracy_key, sensor_key = REFERENCE_KEYS[quantity]
    row = {"comparison": "CanSat minus reference instrument", "quantity": quantity,
           "cansat_value": np.nan, "other_value": np.nan, "difference": np.nan,
           "tolerance": np.nan, "verdict": "not measured", "reason": ""}
    reference = log.get(value_key)
    if reference is None:
        return {**row, "reason": f"no {value_key} in flight_log.yaml"}
    row["other_value"] = float(reference)
    location = log.get("reference_location")
    if location not in LOCATIONS:
        return {**row, "reason": "reference_location must be launch or landing"}
    period = LOCATIONS[location]
    match = windows[(windows["period"] == period) & (windows["quantity"] == quantity)]
    if match.empty:
        return {**row, "reason": f"no '{period}' window: no flight detected"}
    window = match.iloc[0]
    if window["status"] != "accepted":
        return {**row, "reason": f"'{period}' window {window['status']}"}
    when = log.get("reference_time_utc")
    if when is None:
        return {**row, "reason": "no reference_time_utc in flight_log.yaml"}
    start = window_utc(table, window["window_start_s"])
    end = window_utc(table, window["window_end_s"])
    if start is None:
        return {**row, "reason": "the run has no UTC clock to match the reference time"}
    when = pd.to_datetime(when, utc=True)
    gap = max((start - when).total_seconds(), (when - end).total_seconds(), 0.0)
    limit = config["environment"]["reference"]["max_time_gap_s"]
    if gap > limit:
        return {**row, "reason": f"reference read {gap:.0f} s from the window (limit {limit:g} s)"}
    difference = float(window["median"]) - float(reference)
    tolerance = combined(config["environment"]["accuracy"][sensor_key], log.get(accuracy_key))
    row.update({"cansat_value": float(window["median"]), "difference": difference})
    if tolerance is None:
        return {**row, "verdict": "no verdict: accuracy not set",
                "reason": f"set environment.accuracy.{sensor_key} and {accuracy_key}"}
    inside = abs(difference) <= tolerance
    return {**row, "tolerance": tolerance,
            "verdict": "consistent within stated accuracy" if inside
            else "differs by more than the stated accuracy",
            "reason": f"{SENSORS[quantity]} against the reference at {location}"}


SITE_NOTE = ("the two windows are at different places and times, so a difference is not a "
             "measured effect of the surface")


def period_comparison(windows, config, quantity):
    names = sorted(set(windows["period"]))
    first, second = (("before release", "after landing") if "after landing" in names
                     else ("first period", "last period"))
    label = f"{second} minus {first}"
    row = {"comparison": label, "quantity": quantity, "cansat_value": np.nan,
           "other_value": np.nan, "difference": np.nan, "tolerance": np.nan,
           "verdict": "not measured", "reason": ""}
    pick = {name: windows[(windows["period"] == name) & (windows["quantity"] == quantity)]
            for name in (first, second)}
    if any(p.empty for p in pick.values()):
        return {**row, "reason": "no periods to compare"}
    a, b = pick[first].iloc[0], pick[second].iloc[0]
    if a["status"] != "accepted" or b["status"] != "accepted":
        return {**row, "reason": f"{first}: {a['status']}; {second}: {b['status']}"}
    difference = float(b["median"]) - float(a["median"])
    tolerance = config["environment"]["accuracy"][REFERENCE_KEYS[quantity][2]]
    row.update({"cansat_value": float(b["median"]), "other_value": float(a["median"]),
                "difference": difference})
    if tolerance is None:
        return {**row, "verdict": "no verdict: accuracy not set",
                "reason": f"set environment.accuracy.{REFERENCE_KEYS[quantity][2]}; {SITE_NOTE}"}
    return {**row, "tolerance": float(tolerance),
            "verdict": "no difference detectable with this sensor"
            if abs(difference) <= tolerance else "differs by more than sensor accuracy",
            "reason": SITE_NOTE}


# Keys of one entry of the flight log's references: list, and the old single-reading key each maps to.
ENTRY_KEYS = {"location": "reference_location", "time_utc": "reference_time_utc",
              "temperature_c": "reference_temperature_c", "rh_pct": "reference_rh_pct",
              "pressure_hpa": "reference_pressure_hpa", "instrument": "reference_instrument",
              "accuracy_temp_c": "reference_accuracy_temp_c",
              "accuracy_rh_pct": "reference_accuracy_rh_pct"}


def reference_entries(log):
    """[(label, readings in the old single-reading form)] for every reference reading.

    The flight log may hold a list (references:, e.g. tower top and landing spot) or the
    older single reference_* fields. Both are read; the list comes first.
    """
    entries = []
    for number, entry in enumerate(log.get("references") or [], start=1):
        flat = {old: (entry or {}).get(new) for new, old in ENTRY_KEYS.items()}
        entries.append((f"reference {number} ({flat['reference_location'] or 'no location'})", flat))
    if log.get("reference_temperature_c") is not None or log.get("reference_rh_pct") is not None \
            or not entries:
        entries.append((None, log))
    return entries


def ground_comparisons(windows, table, log, config):
    rows = []
    for label, entry in reference_entries(log):
        for q in GROUND_QUANTITIES:
            found = reference_comparison(windows, table, entry, config, q)
            if label:
                found["comparison"] = f"CanSat minus {label}"
            rows.append(found)
    rows += [period_comparison(windows, config, q) for q in GROUND_QUANTITIES]
    return pd.DataFrame(rows, columns=COMPARISON_COLUMNS)


def window_text(windows):
    """Plain-language lines for environment.md."""
    lines = []
    for row in windows.itertuples():
        name = f"{row.period}, {row.quantity} ({row.sensor})"
        if row.status == "accepted":
            unit = "°C" if row.quantity == "temp_c" else "%RH"
            lines.append(f"- {name}: accepted, {row.median:.2f} {unit} (std {row.std:.2f}, "
                         f"{row.readings} readings, slope {row.slope_per_min:+.2f} per min, "
                         f"{row.window_start_s:.0f} to {row.window_end_s:.0f} s)"
                         + (f". {row.reason}" if row.reason else ""))
        else:
            lines.append(f"- {name}: {row.status} ({row.reason})")
        if np.isfinite(row.search_rise_c):
            lines.append(f"  - rise over the whole search period: {row.search_rise_c:+.2f} °C"
                         + (" (heating flag)" if row.flags == "heating" else ""))
    return lines


def mark_windows(ax, windows, quantity, flight, settings):
    """Hatch the settle time, shade accepted windows, mark the end of the search."""
    rows = windows[windows["quantity"] == quantity]
    if flight.get("detected"):
        landing = flight["landing_t_s"]
        ax.axvspan(landing, landing + settings["settle_s"], facecolor="none", hatch="///",
                   edgecolor="#8c8c8c", linewidth=0, label="settle time (not trusted)")
        ax.axvline(landing + settings["search_s"], color="#52514e", linestyle=":",
                   linewidth=1, label="end of search")
    messages = []
    for row in rows.itertuples():
        if row.status == "accepted":
            ax.axvspan(row.window_start_s, row.window_end_s, color="#009e73", alpha=0.25,
                       label="steady window used")
        else:
            messages.append(f"{row.period}: {row.status}")
    if messages:
        ax.text(0.01, 0.95, "; ".join(messages), transform=ax.transAxes, fontsize=7,
                va="top", bbox={"facecolor": "white", "alpha": 0.8, "linewidth": 0})
    handles, labels = ax.get_legend_handles_labels()
    unique = dict(zip(labels, handles))
    if unique:
        ax.legend(unique.values(), unique.keys(), fontsize=7, loc="lower right")


def figure(table, info, flight, windows=None, settings=None):
    fig, axes = plt.subplots(3, 2, figsize=(11, 8), gridspec_kw={"width_ratios": [2.4, 1]})
    for (column, label, colour), (left, right) in zip(QUANTITIES, axes):
        for ax in (left, right):
            ax.grid(color="#e1e0d9")
            ax.ticklabel_format(useOffset=False)
        if column in SENSORS:
            label = f"{label}, {SENSORS[column]}"
        if table[column].isna().all():
            for ax in (left, right):
                ax.text(0.5, 0.5, "not measured", transform=ax.transAxes, ha="center")
            left.set_ylabel(label)
            continue
        left.plot(table["t_rel_s"], table[column], color=colour, linewidth=0.9)
        left.set_ylabel(label)
        if windows is not None and column in SENSORS:
            mark_windows(left, windows, column, flight, settings)
        if table["height_m"].notna().any():
            falling = table["phase"].isin(["release", "descent", "landed"]) & (
                table["t_rel_s"] <= flight["landing_t_s"])
            right.plot(table.loc[falling, column], table.loc[falling, "height_m"], "o",
                       color=colour, markersize=4)
            right.set_ylabel("height (m)")
        else:
            right.text(0.5, 0.5, "no descent", transform=right.transAxes, ha="center")
    axes[2, 0].set_xlabel("time since first packet (s)")
    axes[0, 1].set_title("during descent", fontsize=10)
    fig.suptitle(f"Run {info['run_id']}: environment. Changes during a drop are sensor "
                 "behaviour, not an atmospheric profile.", fontsize=11)
    fig.tight_layout(rect=(0, 0.01, 1, 0.96))
    return fig


def run_environment(table, info, flight, config):
    power, notes, files = load_power(config["paths"]["power"], config["aoi"]["lon"])
    context = power_context(table, power, config)
    table_baselines = baselines(table, flight, config)
    pressure = table_baselines[table_baselines["quantity"].str.startswith("pressure")]
    settings = config["environment"]["ground_window"]
    log = info["flight_log"]
    windows = ground_windows(table, flight, config)
    comparisons = ground_comparisons(windows, table, log, config)
    recorder = Recorder(config, [*info["inputs"], *files],
                        {"environment": config["environment"], "flight": config["flight"]})
    run = info["run_id"]
    recorder.table(windows, "tables", run, "environment_windows.csv")
    recorder.table(comparisons, "tables", run, "environment_comparison.csv")
    recorder.figure(figure(table, info, flight, windows, settings),
                    "figures", run, "environment.png")
    lines = [f"# Environment: run {info['run_id']}", "", f"- Code version: {recorder.version}",
             "", "## Sensors", "",
             "- Temperature: BMP180 (packet field 1). Humidity: DHT11 (field 12). Pressure: "
             "BMP180 (field 2). The DHT11's own temperature is not transmitted.",
             "- All of them sit inside the can: they measure the air in the enclosure, not the "
             "ground surface.", "",
             "## Ground temperature and humidity", "",
             f"Trusted only after a settle time of {settings['settle_s']:g} s after landing "
             f"(provisional until the bench test), from the first {settings['window_s']:g} s "
             f"window whose slope is below the steady limit "
             f"({settings['steady_limit_per_min']['temp_c']:g} °C/min, "
             f"{settings['steady_limit_per_min']['rh_pct']:g} %RH/min), searching up to "
             f"{settings['search_s']:g} s. Before release the latest steady window before "
             "carry-up is used. Without a detected flight, the first and last periods of the "
             "run are tested the same way.", ""]
    lines += window_text(windows)
    if table["rh_pct"].isna().all():
        lines += ["", "Humidity is empty in every row: the DHT11 did not report. That is wiring "
                  "or firmware, outside this pipeline."]
    lines += ["", "## Comparisons", "", markdown_table(comparisons, 2), "",
              "## Pressure (3 s settle after landing, as used for height)", "",
              markdown_table(pressure, 2), "", "## Reference pressure", ""]
    key = "reference_pressure_hpa"
    for label, entry in reference_entries(log):
        name = label or key
        if entry.get(key) is None or table["pressure_hpa"].isna().all() or pressure.empty:
            lines.append(f"- {name}: pressure not measured")
        else:
            value = pressure["median"].iloc[0]
            lines.append(f"- {name}: reference {entry[key]} hPa, CanSat ground {value:.2f} hPa, "
                         f"difference {value - float(entry[key]):+.2f} hPa")
    lines += ["", "## NASA POWER (context only; grid cell is tens of km wide)", ""]
    lines += [f"- {n}" for n in notes]
    if context is None:
        lines.append("- Not measured: no POWER export covering this run in data/raw/power.")
    else:
        lines += [f"- {k}: {'not measured' if v is None else v}" for k, v in context.items()]
    lines += ["", "The DHT11 is slow and inaccurate and the expected temperature change over a "
              "tower drop is under 1 °C.", ""]
    profile = air_profile_decision(flight, config)
    lines += ["## Air against height during the descent", ""]
    if profile["allowed"]:
        recorder.figure(air_profile_figure(table, info, flight), "figures", run, "air_profile.png")
        lines += [f"- Shown in air_profile.png, raw and labelled \"includes sensor lag\": {profile['reason']}.",
                  "- No lapse rate and no finding are taken from it.", ""]
    else:
        lines += [f"- Not shown: {profile['reason']}.", ""]
    recorder.text("\n".join(lines), "tables", run, "environment.md")
    return {"baselines": table_baselines, "windows": windows, "comparisons": comparisons,
            "power": context, "air_profile": profile}, recorder.written


# ---------------------------------------------------------------- bench test of the settle time

def response(t, final, start, tau):
    return final + (start - final) * np.exp(-t / tau)


def fit_step(t, values):
    """Fit the response after a step. Returns (tau, tau uncertainty) or None."""
    from scipy.optimize import curve_fit

    guess = (values[-1], values[0], max(np.ptp(t) / 5.0, 1.0))
    try:
        found, covariance = curve_fit(response, t, values, p0=guess,
                                      bounds=([-np.inf, -np.inf, 0.1], [np.inf, np.inf, np.inf]))
    except (RuntimeError, ValueError):
        return None
    error = float(np.sqrt(covariance[2, 2])) if np.isfinite(covariance[2, 2]) else None
    return float(found[2]), error


def settle_test(run_id, config):
    """Response time of T and RH from a carried-outside run. Prints; never edits config."""
    from .ingest import load_run

    table, info = load_run(run_id, config)
    settings = config["environment"]["settle_test"]
    step = info["flight_log"].get("step_time_utc")
    if step is None:
        return "no step: put step_time_utc (when the CanSat was carried outside) in flight_log.yaml"
    if not table["time_utc"].notna().any():
        return "no step: the run has no UTC clock to match step_time_utc"
    since = (table["time_utc"] - pd.to_datetime(step, utc=True)).dt.total_seconds()
    lines = [f"settle test, run {run_id}, step at {step}"]
    suggestions, fitted = [], {}
    for quantity in GROUND_QUANTITIES:
        pick = (since >= 0) & (since <= settings["fit_max_s"]) & table[quantity].notna()
        name = f"{quantity} ({SENSORS[quantity]})"
        if pick.sum() < settings["min_readings"]:
            lines.append(f"- {name}: no fit, {int(pick.sum())} readings after the step "
                         f"(need {settings['min_readings']})")
            continue
        found = fit_step(since[pick].to_numpy(float), table.loc[pick, quantity].to_numpy(float))
        if found is None:
            lines.append(f"- {name}: the fit failed")
            continue
        tau, error = found
        fitted[quantity] = {"tau_s": float(tau), "error_s": None if error is None else float(error),
                            "readings": int(pick.sum())}
        settle = 5 * math.ceil(4 * tau / 5)
        suggestions.append(settle)
        lines.append(f"- {name}: tau {tau:.1f} s"
                     + (f" +- {error:.1f} s" if error is not None else "")
                     + f" from {int(pick.sum())} readings; settle_s = 4 x tau = {settle} s")
    if suggestions:
        lines.append(f"suggestion: environment.ground_window.settle_s: {max(suggestions)} "
                     "(the slower sensor). config.yaml was not changed.")
    if fitted:
        recorder = Recorder(config, info["inputs"], {"settle_test": settings})
        recorder.json({"run_id": run_id, "step_time_utc": str(step), "quantities": fitted},
                      "tables", "settle_test.json")
        lines.append(f"wrote {config['paths']['tables'] / 'settle_test.json'} (read by the environment stage)")
    return "\n".join(lines)
