"""Landing twin: where the CanSat could come down, from December wind in NASA POWER.

A Monte Carlo of wind drift during the fall. Each sample draws one POWER hour at
random from the chosen December hours, a power-law shear exponent and one
lognormal turbulence factor. The CanSat falls at the speed of the descent twin
and is assumed to move with the wind at once (no lag), in a straight line with
the wind direction held constant with height. This is a climatology of typical
December winds, not a forecast for drop day.
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .. import contracts as C
from ..environment import load_power
from ..outputs import Recorder, markdown_table
from . import descent

CHI2_2DOF = {0.90: 4.605, 0.95: 5.991, 0.99: 9.210}   # chi-square, 2 degrees of freedom


def chosen_hours(power, settings, config):
    """POWER hours inside the years, the date window and the local daytime window."""
    low, high = settings["years"]
    local = power["time_utc"].dt.tz_convert(config["timezone"])
    keep = (local.dt.year >= low) & (local.dt.year <= high)
    start, end = (pd.to_datetime(f"2000-01-01 {t}") for t in settings["wind_window_local"])
    minutes = local.dt.hour * 60 + local.dt.minute
    keep &= (minutes >= start.hour * 60 + start.minute) & (minutes <= end.hour * 60 + end.minute)
    if settings["event_date"]:
        event = pd.to_datetime(settings["event_date"])
        day = local.dt.dayofyear
        keep &= (day - event.dayofyear).abs() <= settings["days_either_side"]
    else:
        keep &= local.dt.month == 12            # the exports are the 1 to 31 December of each year
    table = power[keep]
    valid = table["WS10M"].notna() & table["WD10M"].notna()
    return table[valid], int((~valid).sum())


def fall_profile(vt, height, gravity, step):
    """Time grid and the height above ground at each step of a fall from rest."""
    seconds = float(descent.fall_time(height, vt, gravity))
    t = np.append(np.arange(0.0, seconds, step), seconds)
    return t, np.maximum(height - descent.distance(t, vt, gravity), 0.0)


def simulate(hours, vt, height, settings, gravity, rng):
    """Drift east and north in metres for every sample."""
    n = settings["samples"]
    pick = hours.iloc[rng.integers(0, len(hours), n)]
    speed10 = pick["WS10M"].to_numpy()
    from_deg = pick["WD10M"].to_numpy()
    alpha = rng.uniform(*settings["shear_exponent"], n)
    gust = rng.lognormal(0.0, settings["turbulence_sigma"], n)
    t, z = fall_profile(vt, height, gravity, settings["time_step_s"])
    dt = np.diff(t)
    mid = np.maximum((z[:-1] + z[1:]) / 2, 1.0)
    ratio = (mid[None, :] / settings["wind_reference_height_m"]) ** alpha[:, None]
    along = (speed10 * gust)[:, None] * ratio * dt[None, :]       # metres moved by the wind
    total = along.sum(axis=1)
    toward = np.radians(from_deg + 180.0)                           # "from" direction: drift is opposite
    return total * np.sin(toward), total * np.cos(toward)


def ellipse(east, north, share):
    """Centre, semi-axes (m) and the angle of the long axis, clockwise from north."""
    cov = np.cov(np.vstack([east, north]))
    values, vectors = np.linalg.eigh(cov)
    scale = CHI2_2DOF[share]
    major, minor = np.sqrt(np.maximum(values[::-1], 0) * scale)
    vx, vy = vectors[:, 1]
    return {"east_m": float(east.mean()), "north_m": float(north.mean()),
            "semi_major_m": float(major), "semi_minor_m": float(minor),
            "angle_deg": float(math.degrees(math.atan2(vx, vy)) % 180)}


def fall_options(config, settings, descent_result):
    """(label, terminal speed, source) for each parachute to run."""
    d = config["twin"]["descent"]
    density, g = descent_result["density"], d["gravity_ms2"]
    options = []
    fit = descent_result.get("fit")
    if descent_result.get("status") == "fit_supported" and fit and fit["value"] is not None:
        options.append(("fitted to this flight", fit["terminal_speed_ms"], "measured drop"))
    mass_list = descent.masses(d)
    configured = [o for o in descent.drag_options(d) if o["source"] == "configured"]
    if d["mass_kg"] is not None and configured:
        for o in configured:
            options.append((o["name"], descent.terminal_speed(d["mass_kg"], o["cda"], density, g),
                            "configured design values, not measured"))
    elif not options:
        mass, source = mass_list[0]
        for o in descent.drag_options(d):
            options.append((f"{mass:g} kg, {o['name']}",
                            descent.terminal_speed(mass, o["cda"], density, g), source))
    return options


def landing_figure(points, radii, share, tower_known):
    fig, ax = plt.subplots(figsize=(7.2, 7.2))
    colours = ["#1D5D90", "#2E8577", "#B0604A", "#E5AE41"]
    for colour, (height, frame) in zip(colours, points.groupby("height_m")):
        ax.scatter(frame["east_m"], frame["north_m"], s=4, alpha=0.35, color=colour,
                   label=f"{height:g} m")
    if tower_known:
        for r in radii:
            ax.add_patch(plt.Circle((0, 0), r, fill=False, ls="--", color="#586378", lw=0.8))
            ax.annotate(f"{r} m", (0, r), fontsize=8, color="#586378", ha="center", va="bottom")
    ax.plot(0, 0, "k^", label="release point")
    ax.set_aspect("equal")
    ax.set_xlabel("east of the release point (m)")
    ax.set_ylabel("north of the release point (m)")
    ax.set_title("Wind drift during the fall, December winds (Monte Carlo)")
    ax.legend(title="release height", loc="upper right", fontsize=8)
    ax.grid(color="#dfe4ec")
    return fig


def run_landing_twin(config, descent_result, run_id=None, info=None):
    """Write the landing twin outputs. Returns (result, files)."""
    settings = config["twin"]["landing"]
    if not config["twin"]["enabled"]:
        return {"enabled": False}, []
    folder = config["paths"]["power"]
    power, notes, power_files = load_power(folder, config["aoi"]["lon"])
    if power is None or power.empty:
        reason = "input missing: NASA POWER hourly CSV files in " + str(folder)
        return {"enabled": True, "state": {"status": "input missing", "reason": reason},
                "exports": {}, "reason": reason}, []
    hours, missing = chosen_hours(power, settings, config)
    if hours.empty:
        reason = "no valid POWER wind hours in the chosen years, dates and daytime window"
        return {"enabled": True, "state": {"status": "not measured", "reason": reason},
                "exports": {}, "reason": reason}, []

    d = config["twin"]["descent"]
    height_list, height_source = descent.heights(info, config, d)
    known = height_source != "example height, not a plan"
    tower = config.get("tower") or {}
    options = fall_options(config, settings, descent_result)
    rng = np.random.default_rng(settings["seed"])
    gravity, share = d["gravity_ms2"], settings["ellipse_share"]

    rows, points, shares = [], [], []

    def add(option, height, quantity, value, unit, note=""):
        rows.append({"option": option, "height_m": height,
                     "height_source": height_source if height is not None else "",
                     "quantity": quantity, "value": value, "unit": unit, "note": note})

    # wind data checks, so the assumptions can be compared with the data
    ws, ws50 = hours["WS10M"], hours["WS50M"]
    add("wind data", None, "hours used", len(hours), "hours",
        f"POWER {settings['years'][0]} to {settings['years'][1]}, local {settings['wind_window_local'][0]} "
        f"to {settings['wind_window_local'][1]}; {missing} hours with no wind value left out")
    for q in settings["drift_percentiles"]:
        add("wind data", None, f"wind speed at 10 m, {q}th percentile",
            float(np.percentile(ws, q)), "m/s", "MERRA-2 grid cell of 0.5 x 0.625 degrees")
    both = hours[(ws > 0.5) & ws50.notna()]
    if len(both):
        exponent = np.log(both["WS50M"] / both["WS10M"]) / np.log(50 / settings["wind_reference_height_m"])
        low, high = np.percentile(exponent, [5, 95])
        add("wind data", None, "shear exponent from 10 and 50 m wind, 5th to 95th percentile",
            f"{low:.2f} to {high:.2f}", "", f"configured range {settings['shear_exponent'][0]:g} to "
            f"{settings['shear_exponent'][1]:g} is an assumption; this is the data's own spread")

    for label, vt, source in options:
        for height in height_list:
            east, north = simulate(hours, vt, height, settings, gravity, rng)
            distance = np.hypot(east, north)
            fall = float(descent.fall_time(height, vt, gravity))
            add(label, height, "terminal speed used", vt, "m/s", source)
            add(label, height, "fall time", fall, "s")
            for q in settings["drift_percentiles"]:
                add(label, height, f"drift distance, {q}th percentile",
                    float(np.percentile(distance, q)), "m", "")
            e = ellipse(east, north, share)
            add(label, height, f"{share:.0%} landing ellipse centre east / north",
                f"{e['east_m']:.0f} / {e['north_m']:.0f}", "m", "from the release point")
            add(label, height, f"{share:.0%} landing ellipse semi-axes major / minor",
                f"{e['semi_major_m']:.0f} / {e['semi_minor_m']:.0f}", "m", "")
            add(label, height, f"{share:.0%} landing ellipse long-axis direction",
                e["angle_deg"], "degrees clockwise from north", "")
            if known:
                for r in settings["tower_radii_m"]:
                    value = float((distance <= r).mean())
                    add(label, height, f"share landing within {r} m of the tower", value,
                        "fraction", "")
                    shares.append({"option": label, "height_m": height, "radius_m": r, "share": value})
            keep = rng.choice(len(east), min(settings["points_exported"], len(east)), replace=False)
            points.append(pd.DataFrame({"option": label, "height_m": height,
                                        "east_m": east[keep], "north_m": north[keep]}))
    summary = pd.DataFrame(rows, columns=C.CSV_COLUMNS["twin_landing_summary.csv"])
    points = pd.concat(points, ignore_index=True)

    run = run_id or "twin"
    recorder = Recorder(config, [*power_files, *(info["inputs"] if info else [])],
                        {"twin_landing": {k: v for k, v in settings.items()}})
    recorder.table(summary, "tables", run, "twin_landing_summary.csv")
    recorder.table(points, "tables", run, "twin_landing_points.csv")
    first = options[0][0]
    recorder.figure(landing_figure(points[points["option"] == first], settings["tower_radii_m"],
                                   share, known), "figures", run, "twin_landing.png")

    drift_text = []
    for label, _, _ in options:
        for height in height_list:
            sub = summary[(summary["option"] == label) & (summary["height_m"] == height)]
            p95 = sub[sub["quantity"].str.contains("95th percentile")]["value"]
            drift_text.append((label, height, float(p95.iloc[0])))
    limits = ["POWER wind is a 0.5 x 0.625 degree grid-cell average at 10 m. Wind next to a "
              "high-rise on the shore is different (gusts, channelling between buildings).",
              "It is the typical December wind, not a forecast for drop day.",
              "The wind direction is held constant with height and turbulence is one factor per "
              "sample. The CanSat is assumed to move with the wind at once.",
              "The shear exponent range is an assumption: compare it with the data's own spread "
              "above. Tower position is the AOI centre and has not been confirmed on site.",
              "Heights are examples until `release_height_m` is set, so shares of the tower are "
              "not given until then." if not known else
              "Shares of the tower use the release height from the flight log or config.yaml.",
              "A water landing is likely: this says where, not whether it can be recovered."]
    lines = ["# Landing twin", "", f"- Code version: {recorder.version}",
             f"- Kind: Monte Carlo of wind drift, {settings['samples']} samples, seed {settings['seed']}.",
             f"- Wind: {len(hours)} POWER hours, " + "; ".join(n for n in notes[:1]) + " ...",
             f"- Heights: {height_source}.", "",
             "## 95th percentile drift distance", ""]
    lines.append(markdown_table(pd.DataFrame(
        [[a, f"{b:g}", f"{c:.0f}"] for a, b, c in drift_text],
        columns=["Parachute", "Height (m)", "Drift (m)"])))
    if known:
        lines += ["", "## Share landing near the tower", ""]
        lines.append(markdown_table(pd.DataFrame(
            [[s["option"], f"{s['height_m']:g}", s["radius_m"], f"{s['share']:.0%}"] for s in shares],
            columns=["Parachute", "Height (m)", "Radius (m)", "Share"])))
    lines += ["", "## Limits", ""] + [f"- {t}" for t in limits]
    recorder.text("\n".join(lines) + "\n", "tables", run, "twin_landing.md")

    state = {"status": "ok", "reason": None, "samples": settings["samples"], "seed": settings["seed"],
             "hours_used": len(hours), "years": settings["years"], "window_local": settings["wind_window_local"],
             "height_source": height_source, "heights_m": height_list, "example_heights": not known,
             "options": [o[0] for o in options], "ellipse_share": share,
             "tower": {"lat": tower.get("lat"), "lon": tower.get("lon"), "height_m": tower.get("height_m")},
             "radii_m": settings["tower_radii_m"], "shares": shares or None,
             "shares_reason": None if known else "input missing: release_height_m (example heights only)",
             "limits": limits}
    return {"enabled": True, "state": state, "summary": summary, "points": points, "shares": shares,
            "exports": {"twin_landing_summary.csv": summary, "twin_landing_points.csv": points},
            "reason": None}, recorder.written


def attach(descent_result, landing_result):
    """Put the landing twin into the descent twin's dashboard state and exports."""
    if not descent_result.get("enabled") or not landing_result.get("enabled"):
        return
    state = descent_result["state"]
    state["landing"] = landing_result["state"]
    descent_result["exports"].update(landing_result["exports"])
    if landing_result["state"]["status"] == "ok":
        state["can_claim"].append(
            "The landing view shows how far typical December wind could carry the CanSat during "
            "the fall, as a spread of samples (not a forecast).")
        state["cannot_claim"].append(
            "Landing spread uses grid-cell wind at 10 m and one fixed direction, and it is not "
            "the wind on drop day.")
