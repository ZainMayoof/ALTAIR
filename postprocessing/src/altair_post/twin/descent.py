"""Descent twin: how fast and how long should the CanSat fall under a parachute?

A calibrated scenario model, not a flight simulator. It assumes:
- quadratic air drag and a canopy that is already open at release;
- still air (no wind, no up or down draughts) and one constant air density;
- a straight vertical fall.

Fall from rest under quadratic drag has closed forms. With terminal speed
v_t = sqrt(2 m g / (rho Cd A)):
    speed    v(t) = v_t tanh(g t / v_t)
    distance s(t) = (v_t^2 / g) ln cosh(g t / v_t)

Mass, canopy size and Cd are not measured yet, so with no flight the twin shows a
table for the masses that appear in team documents, combined with drag areas that
also come from team documents. Those are examples, never measurements.
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import optimize, stats

from .. import R_D
from .. import contracts as C
from ..outputs import Recorder

PALETTE = ["#0072b2", "#d55e00", "#009e73", "#cc79a7", "#e69f00", "#56b4e9"]


# ----------------------------------------------------------------- the physics

def terminal_speed(mass_kg, drag_area_m2, density, gravity):
    """v_t in m/s. drag_area_m2 is Cd times the area the Cd refers to."""
    return math.sqrt(2.0 * mass_kg * gravity / (density * drag_area_m2))


def speed(t, vt, gravity):
    return vt * np.tanh(gravity * np.asarray(t, float) / vt)


def distance(t, vt, gravity):
    """Metres fallen after t seconds. ln cosh x is written so that it cannot overflow."""
    x = gravity * np.maximum(np.asarray(t, float), 0.0) / vt
    return vt ** 2 / gravity * (x + np.log1p(np.exp(-2.0 * x)) - math.log(2.0))


def fall_time(height_m, vt, gravity):
    """Seconds to fall height_m from rest: the inverse of distance()."""
    y = gravity * np.asarray(height_m, float) / vt ** 2
    return vt / gravity * (y + np.log1p(np.sqrt(-np.expm1(-2.0 * y))))


def mean_speed(t_from, t_to, vt, gravity):
    """Average speed between two times after release, as a straight-line fit would see it."""
    return float((distance(t_to, vt, gravity) - distance(t_from, vt, gravity)) / (t_to - t_from))


# ------------------------------------------------------------ what goes in

def canopy_area(diameter_m=None, area_m2=None):
    if area_m2:
        return float(area_m2)
    return math.pi / 4.0 * diameter_m ** 2 if diameter_m else None


def masses(settings):
    """(mass in kg, where it came from). Candidates are numbers seen in documents."""
    found = []
    if settings["mass_kg"] is not None:
        found.append((float(settings["mass_kg"]), "configured mass_kg"))
    found += [(float(m), "team document, not measured") for m in settings["mass_kg_candidates"]
              if settings["mass_kg"] is None or abs(m - settings["mass_kg"]) > 1e-9]
    return found


def drag_options(settings):
    """Drag areas to try: the configured one (if any) and the ones quoted in documents."""
    options = []
    area = canopy_area(settings["canopy_diameter_m"], settings["canopy_area_m2"])
    # a Cd means nothing without the area it refers to, so all three must be set
    if area and settings["drag_coefficient"] and settings["area_reference"]:
        options.append({"name": f"configured: Cd {settings['drag_coefficient']:g} on "
                                f"{settings['area_reference']} area",
                        "source": "configured", "cd": settings["drag_coefficient"], "area": area,
                        "area_reference": settings["area_reference"]})
        for other in settings.get("canopy_alternatives") or []:
            options.append({"name": f"configured: Cd {settings['drag_coefficient']:g}, {other['name']}",
                            "source": "configured", "cd": settings["drag_coefficient"],
                            "area": canopy_area(other["diameter_m"]),
                            "area_reference": other["area_reference"]})
    for example in settings["drag_examples"]:
        options.append({"name": example["name"], "source": "team document, not measured",
                        "cd": example["cd"], "area": canopy_area(example["diameter_m"]),
                        "area_reference": example["area_reference"]})
    for option in options:
        option["cda"] = option["cd"] * option["area"]
    return options


def air_density(table, flight, settings):
    """Density from the run's ground pressure and temperature, else the configured value."""
    ground = (flight or {}).get("ground") if flight else None
    if ground and ground.get("after_hpa") and table is not None:
        landed = table[table["phase"] == "landed"]["temp_c"].dropna()
        temps = landed if len(landed) else table["temp_c"].dropna()
        if len(temps):
            kelvin = float(temps.median()) + 273.15
            return (ground["after_hpa"] * 100.0 / (R_D * kelvin),
                    "measured: ground pressure after landing and median temperature "
                    "(humidity ignored)")
    return float(settings["air_density_kgm3"]), "configured assumption"


def heights(info, config, settings):
    """(metres, where from) for the prediction table."""
    log = (info or {}).get("flight_log", {}) if info else {}
    known = log.get("release_height_m") or config.get("release_height_m")
    if known:
        return [float(known)], ("flight_log.yaml" if log.get("release_height_m") else "config.yaml")
    return [float(h) for h in settings["example_heights_m"]], "example height, not a plan"


# ------------------------------------------------------- prediction table

def prediction_table(config, settings, density, density_source, height_list, height_source):
    req = config["requirements"]
    g = settings["gravity_ms2"]
    references = {r["key"]: r for r in settings["reference_speeds"]}
    pdr_low, pdr_high = req["pdr_descent_ms"]
    rows = []
    for mass, mass_source in masses(settings):
        for option in drag_options(settings):
            vt = terminal_speed(mass, option["cda"], density, g)
            for height in height_list:
                seconds = float(fall_time(height, vt, g))
                average = height / seconds
                cdr = references["cdr_target"]["range_ms"]
                rows.append({
                    "mass_kg": mass, "mass_source": mass_source, "drag_option": option["name"],
                    "drag_source": option["source"],
                    "area_reference": option["area_reference"], "cd": option["cd"],
                    "area_m2": option["area"], "drag_area_m2": option["cda"],
                    "air_density_kgm3": density, "density_source": density_source,
                    "terminal_speed_ms": vt, "height_m": height, "height_source": height_source,
                    "fall_time_s": seconds, "mean_speed_ms": average,
                    "images_at_target_rate": seconds * req["images_per_s"],
                    "mean_speed_within_pdr": bool(pdr_low <= average <= pdr_high),
                    "mean_speed_within_cdr_target": bool(cdr[0] <= average <= cdr[1]),
                    "difference_from_mcr_estimate_ms":
                        average - references["mcr_estimate"]["speed_ms"]})
    return pd.DataFrame(rows)


def camera_table(settings, camera, height_list):
    """Ground footprint (and pixel size if the image width is known) against height."""
    fov = camera.get("hfov_deg")
    if fov is None:
        return None, "not measured: needs camera.hfov_deg"
    width = settings["image_width_px"]
    rows = [{"height_m": h, "footprint_width_m": 2 * h * math.tan(math.radians(fov) / 2),
             "gsd_cm": (200 * h * math.tan(math.radians(fov) / 2) / width) if width else np.nan}
            for h in height_list]
    note = None if width else "pixel size not measured: needs twin.descent.image_width_px"
    return pd.DataFrame(rows), note


# --------------------------------------------------------- fit to a real drop

def fit_terminal_speed(t, height, release_t, gravity, start_speed):
    """Fit release height and terminal speed (two parameters) to the measured heights.

    t is measured from the first packet. Returns None if it cannot be fitted.
    """
    def model(time, top, vt):
        return top - distance(time - release_t, vt, gravity)

    try:
        best, covariance = optimize.curve_fit(
            model, t, height, p0=[float(height[0]), start_speed],
            bounds=([0.0, 0.5], [2000.0, 80.0]))
    except (RuntimeError, ValueError):
        return None
    errors = np.sqrt(np.diag(covariance))
    if not np.all(np.isfinite(errors)):
        return None
    residuals = height - model(t, *best)
    reach = stats.t.ppf(0.975, len(t) - 2)
    return {"release_height_m": float(best[0]), "terminal_speed_ms": float(best[1]),
            "terminal_speed_halfwidth_ms": float(reach * errors[1]),
            "release_height_halfwidth_m": float(reach * errors[0]),
            "rmse_m": float(np.sqrt(np.mean(residuals ** 2))), "n": int(len(t)),
            "residuals_m": residuals, "t_s": t, "height_m": height}


def fit_rows(table, flight, settings):
    """The packets the fit uses: from release up to, not including, the landing reading."""
    data = table.dropna(subset=["t_rel_s", "height_m"])
    # the landing reading is already on the ground, where the model would keep falling
    return data[(data["t_rel_s"] >= flight["release_t_s"]) & (data["t_rel_s"] < flight["landing_t_s"])
                & (data["height_m"] > settings["min_height_m"])]


def fit_run(table, flight, settings):
    """Fit one drop. Returns a result dictionary; 'value' is None when not measured."""
    nothing = {"value": None, "n": 0}
    if not flight or not flight.get("detected") or flight.get("release_t_s") is None:
        return {**nothing, "reason": "no drop with known times"}
    release_t, landing_t = flight["release_t_s"], flight["landing_t_s"]
    data = fit_rows(table, flight, settings)
    if len(data) < settings["min_fit_points"]:
        return {**nothing, "n": len(data),
                "reason": f"fewer than {settings['min_fit_points']} height readings during "
                          "the descent for a two-parameter fit"}
    g = settings["gravity_ms2"]
    t, height = data["t_rel_s"].to_numpy(float), data["height_m"].to_numpy(float)
    start = flight["descent_rate"]["value"] or 7.0
    found = fit_terminal_speed(t, height, release_t, g, start)
    if found is None:
        return {**nothing, "n": len(data), "reason": "the fit did not converge"}
    # the release time is only known to about one packet: refit with it moved
    shifts = []
    for shift in (-settings["release_shift_s"], settings["release_shift_s"]):
        moved = fit_terminal_speed(t, height, release_t + shift, g, start)
        if moved:
            shifts.append(moved["terminal_speed_ms"])
    found.update({"value": found["terminal_speed_ms"], "reason": None,
                  "release_shift_range_ms": [min(shifts), max(shifts)] if shifts else None,
                  "release_t_s": release_t})
    return found


def implied_drag_areas(fit, density, settings):
    """Cd*A that each mass would need to give the fitted terminal speed."""
    g = settings["gravity_ms2"]
    low = fit["terminal_speed_ms"] - fit["terminal_speed_halfwidth_ms"]
    high = fit["terminal_speed_ms"] + fit["terminal_speed_halfwidth_ms"]
    rows = []
    for mass, source in masses(settings):
        area = lambda v: 2.0 * mass * g / (density * v ** 2)
        rows.append({"mass_kg": mass, "mass_source": source,
                     "drag_area_m2": area(fit["terminal_speed_ms"]),
                     "drag_area_low_m2": area(high) if high > 0 else np.nan,
                     "drag_area_high_m2": area(low) if low > 0 else np.nan})
    return pd.DataFrame(rows)


def check_against_measurement(prediction, flight, settings):
    """Compare measured descent rate with each candidate's predicted average speed."""
    rate = flight["descent_rate"]
    if rate["value"] is None or "t_from" not in rate:
        return None
    g = settings["gravity_ms2"]
    start, end = rate["t_from"] - flight["release_t_s"], rate["t_to"] - flight["release_t_s"]
    rows = []
    unique = prediction.drop_duplicates(["mass_kg", "drag_option"])
    for row in unique.itertuples():
        predicted = mean_speed(start, end, row.terminal_speed_ms, g)
        difference = rate["value"] - predicted
        rows.append({"mass_kg": row.mass_kg, "mass_source": row.mass_source,
                     "drag_option": row.drag_option, "drag_source": row.drag_source,
                     "predicted_mean_speed_ms": predicted, "measured_rate_ms": rate["value"],
                     "difference_ms": difference,
                     "flagged": bool(abs(difference) > settings["residual_flag_ms"])})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ outputs

def prediction_figure(prediction, config, settings):
    fig, ax = plt.subplots(figsize=(8.5, 4.8))
    low, high = config["requirements"]["pdr_descent_ms"]
    cdr = next(r for r in settings["reference_speeds"] if r["key"] == "cdr_target")["range_ms"]
    mcr = next(r for r in settings["reference_speeds"] if r["key"] == "mcr_estimate")
    ax.axhspan(low, high, color="#e1e0d9", alpha=0.7, label=f"PDR requirement {low:g} to {high:g} m/s")
    ax.axhspan(cdr[0], cdr[1], color="#56b4e9", alpha=0.25,
               label=f"CDR target {cdr[0]:g} to {cdr[1]:g} m/s")
    ax.axhline(mcr["speed_ms"], color="black", linestyle=":", linewidth=1,
               label=f"MCR estimate {mcr['speed_ms']:g} m/s (out of date)")
    unique = prediction.drop_duplicates(["mass_kg", "drag_option"])
    for colour, (name, part) in zip(PALETTE, unique.groupby("drag_option", sort=False)):
        ax.plot(part["mass_kg"] * 1000, part["terminal_speed_ms"], "o-", color=colour,
                label=name, markersize=5)
    ax.set_xlabel("mass (g): values seen in team documents, none measured")
    ax.set_ylabel("terminal speed (m/s)")
    ax.set_title("Descent twin: predicted terminal speed (EXAMPLE drag areas from documents)")
    ax.grid(color="#e1e0d9")
    ax.legend(frameon=False, fontsize=7)
    return fig


def fit_figure(fit, flight, run, settings):
    g = settings["gravity_ms2"]
    fig, axes = plt.subplots(2, 1, figsize=(8.5, 6), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1]})
    t0 = fit["release_t_s"]
    grid = np.linspace(fit["t_s"].min(), fit["t_s"].max(), 200)
    axes[0].plot(fit["t_s"] - t0, fit["height_m"], "o", color="#0072b2", label="pressure height")
    axes[0].plot(grid - t0, fit["release_height_m"] - distance(grid - t0, fit["terminal_speed_ms"], g),
                 color="black", label=f"twin fit: terminal speed {fit['terminal_speed_ms']:.2f} "
                                      f"± {fit['terminal_speed_halfwidth_ms']:.2f} m/s")
    axes[0].set_ylabel("height above landing point (m)")
    axes[0].set_title(f"Run {run}: descent twin fitted to the measured heights")
    axes[0].legend(frameon=False, fontsize=8)
    axes[0].grid(color="#e1e0d9")
    axes[1].axhline(0, color="black", linewidth=0.8)
    axes[1].plot(fit["t_s"] - t0, fit["residuals_m"], "o", color="#d55e00")
    axes[1].set_ylabel("measured minus twin (m)")
    axes[1].set_xlabel("time since release (s)")
    axes[1].grid(color="#e1e0d9")
    return fig


def money(value, unit="", digits=2):
    return "not measured" if value is None or (isinstance(value, float) and math.isnan(value)) \
        else f"{value:.{digits}f}{unit}"


def limits():
    return ["Quadratic drag, canopy open at release, still air, one constant air density.",
            "Mass, canopy size and Cd are not measured: numbers using team-document values "
            "are examples, not predictions of our CanSat.",
            "A 1 packet/s record gives 10 to 30 height points, so at most two parameters "
            "(release height and terminal speed) are fitted.",
            "Heights come from pressure and have no ground truth; the release time is known "
            "only to about one packet.",
            "Humidity is ignored in the air density."]


def report(run, fit, implied, check, prediction, camera_note, density, density_source,
           needs, settings, version, status, reasons):
    lines = [f"# Descent twin: {run or 'no flight'}", "", f"- Code version: {version}",
             "- Kind: calibrated scenario model, not a flight simulator.",
             f"- Air density {density:.3f} kg/m³ ({density_source})"]
    if needs:
        lines.append("- Fill in these `config.yaml` keys for real predictions: "
                     + ", ".join(needs))
    lines += ["", "## Predicted terminal speed (examples from team documents)", ""]
    unique = prediction.drop_duplicates(["mass_kg", "drag_option"])
    lines += ["| Mass (kg) | Drag area used | Cd·A (m²) | Terminal speed (m/s) |", "|---|---|---|---|"]
    lines += [f"| {r.mass_kg:g} | {r.drag_option} | {r.drag_area_m2:.3f} | "
              f"{r.terminal_speed_ms:.2f} |" for r in unique.itertuples()]
    height_source = prediction["height_source"].iloc[0]
    levels = list(dict.fromkeys(prediction["height_m"]))
    lines += ["", f"## Fall time and images at the target rate (heights: {height_source})", "",
              "Each cell: fall time, number of images. Mean speed and the PDR and CDR checks "
              "per height are in `twin_descent_prediction.csv`.", "",
              "| Mass (kg) | Drag area used | " + " | ".join(f"{h:g} m" for h in levels) + " |",
              "|---|---|" + "---|" * len(levels)]
    for (mass, option), part in prediction.groupby(["mass_kg", "drag_option"], sort=False):
        cells = {r.height_m: f"{r.fall_time_s:.0f} s, {r.images_at_target_rate:.0f}"
                 for r in part.itertuples()}
        lines.append(f"| {mass:g} | {option} | " + " | ".join(cells[h] for h in levels) + " |")
    lines += ["", f"- Camera footprint: {camera_note or 'see twin_descent_camera.csv'}"]
    if fit is not None:
        lines += ["", "## Fit to the measured drop", ""]
        if fit["value"] is None:
            lines.append(f"- Not measured: {fit['reason']}.")
        elif status != "fit_supported":
            lines.append("- **model not supported by this flight.** " + "; ".join(reasons) + ". "
                         "The fit is not shown as a result: look at the flight data instead.")
        else:
            lines += [f"- Terminal speed {fit['terminal_speed_ms']:.2f} ± "
                      f"{fit['terminal_speed_halfwidth_ms']:.2f} m/s (95%, {fit['n']} packets), "
                      f"release height {fit['release_height_m']:.1f} m, "
                      f"root-mean-square residual {fit['rmse_m']:.2f} m."]
            if fit["release_shift_range_ms"]:
                lines.append(f"- Moving the release time by one packet changes it to "
                             f"{fit['release_shift_range_ms'][0]:.2f} to "
                             f"{fit['release_shift_range_ms'][1]:.2f} m/s.")
            lines += ["", "### Drag area each mass would need", "",
                      "| Mass (kg) | Cd·A (m²) | 95% range |", "|---|---|---|"]
            lines += [f"| {r.mass_kg:g} | {r.drag_area_m2:.3f} | "
                      f"{money(r.drag_area_low_m2, digits=3)} to {money(r.drag_area_high_m2, digits=3)} |"
                      for r in implied.itertuples()]
            lines.append("- A Cd is only quoted once the canopy area, its reference "
                         "(projected or flat) and the mass are set in config.yaml.")
    if check is not None:
        lines += ["", f"## Measured descent rate against each prediction "
                      f"(flag above {settings['residual_flag_ms']} m/s)", "",
                  "| Mass (kg) | Drag area used | Predicted (m/s) | Measured (m/s) | Difference | Flag |",
                  "|---|---|---|---|---|---|"]
        lines += [f"| {r.mass_kg:g} | {r.drag_option} | {r.predicted_mean_speed_ms:.2f} | "
                  f"{r.measured_rate_ms:.2f} | {r.difference_ms:+.2f} | {'FLAGGED' if r.flagged else 'ok'} |"
                  for r in check.itertuples()]
    refs = {r["key"]: r for r in settings["reference_speeds"]}
    lines += ["", "## Reference speeds", "",
              f"- PDR requirement: {settings['_pdr'][0]:g} to {settings['_pdr'][1]:g} m/s.",
              f"- CDR target: {refs['cdr_target']['range_ms'][0]:g} to "
              f"{refs['cdr_target']['range_ms'][1]:g} m/s ({refs['cdr_target']['source']}).",
              f"- MCR parachute estimate: {refs['mcr_estimate']['speed_ms']:g} m/s "
              f"({refs['mcr_estimate']['source']}). These documents disagree.",
              "", "## Limits", ""] + [f"- {t}" for t in limits()]
    return "\n".join(lines) + "\n"


# --------------------------------------------- samples, verdict, state and exports

def sample_frame(table, flight, fit, settings):
    """Measured heights around the drop, with the model beside them when there is a fit.

    t_s is seconds since release. Speeds are between consecutive fitted packets. A sample
    is flagged when its speed differs from the model's by more than residual_flag_ms.
    """
    columns = C.CSV_COLUMNS["twin_flight.csv"]
    release, landing = flight["release_t_s"], flight["landing_t_s"]
    margin = settings["plot_margin_s"]
    data = table.dropna(subset=["t_rel_s", "height_m"])
    data = data[(data["t_rel_s"] >= release - margin) & (data["t_rel_s"] <= landing + margin)]
    frame = pd.DataFrame({"t_s": (data["t_rel_s"] - release).to_numpy(),
                          "height_m": data["height_m"].to_numpy()})
    for name in columns[2:]:
        frame[name] = np.nan
    frame["flagged"] = pd.array([pd.NA] * len(frame), dtype="boolean")
    if fit is None or fit["value"] is None:
        return frame[columns]
    g, vt, top = settings["gravity_ms2"], fit["terminal_speed_ms"], fit["release_height_m"]
    used = ((frame["t_s"] >= 0) & (frame["t_s"] < landing - release)
            & (frame["height_m"] > settings["min_height_m"])).to_numpy()
    t, h = frame["t_s"].to_numpy(), frame["height_m"].to_numpy()
    model = top - distance(t, vt, g)
    frame.loc[used, "model_height_m"] = model[used]
    frame.loc[used, "height_residual_m"] = (h - model)[used]
    where = np.flatnonzero(used)
    for a, b in zip(where[:-1], where[1:]):
        if b != a + 1 or t[b] <= t[a]:
            continue
        measured = (h[a] - h[b]) / (t[b] - t[a])
        modelled = (distance(t[b], vt, g) - distance(t[a], vt, g)) / (t[b] - t[a])
        frame.loc[b, ["speed_ms", "model_speed_ms", "speed_residual_ms"]] = [
            measured, modelled, measured - modelled]
        frame.loc[b, "flagged"] = bool(abs(measured - modelled) > settings["residual_flag_ms"])
    return frame[columns]


def judge(fit, frame, flight, settings):
    """(status, reasons). The twin never shows a fit the flight cannot back up."""
    if not flight or not flight.get("detected"):
        return "prediction_only", ["no drop with known release and landing times"]
    if fit is None or fit["value"] is None:
        return "not_supported", [fit["reason"] if fit else "no fit"]
    reasons = []
    flagged = frame["flagged"].dropna().astype(bool)
    if len(flagged) < 2:
        reasons.append("fewer than 2 speed samples to check the fit against")
    else:
        share = float(flagged.mean())
        if share > settings["max_flagged_share"]:
            reasons.append(f"{share:.0%} of speed samples differ from the model by more than "
                           f"{settings['residual_flag_ms']:g} m/s (limit "
                           f"{settings['max_flagged_share']:.0%})")
    if fit["rmse_m"] > settings["max_rmse_m"]:
        reasons.append(f"height residual {fit['rmse_m']:.1f} m is above the {settings['max_rmse_m']:g} m limit")
    if fit["terminal_speed_halfwidth_ms"] > settings["max_speed_uncertainty_share"] * fit["terminal_speed_ms"]:
        reasons.append(f"the 95% range of the terminal speed (± {fit['terminal_speed_halfwidth_ms']:.1f} m/s) "
                       f"is wider than {settings['max_speed_uncertainty_share']:.0%} of it")
    if fit["terminal_speed_ms"] < 0.6 or fit["terminal_speed_ms"] > 79.0:
        reasons.append("the fitted speed sits at the edge of the allowed range")
    return ("not_supported" if reasons else "fit_supported"), reasons


def whatif_tables(config, settings, density, top, top_source):
    """Model results on a fixed grid of mass and drag area, so the dashboard only looks up."""
    g, rate = settings["gravity_ms2"], config["requirements"]["images_per_s"]
    low, high, step = settings["whatif"]["drag_area_m2"]
    areas = [round(low + k * step, 6) for k in range(int(round((high - low) / step)) + 1)]
    summary, curves = [], []
    for mass, _ in masses(settings):
        for area in areas:
            vt = terminal_speed(mass, area, density, g)
            seconds = float(fall_time(top, vt, g))
            summary.append({"mass_kg": mass, "drag_area_m2": area, "terminal_speed_ms": vt,
                            "fall_time_s": seconds, "images_at_target_rate": seconds * rate,
                            "height_m": top})
            t = np.unique(np.append(np.arange(0.0, seconds, settings["curve_step_s"]), seconds))
            curves.append(pd.DataFrame({"mass_kg": mass, "drag_area_m2": area, "t_s": t,
                                        "height_m": np.maximum(top - distance(t, vt, g), 0.0),
                                        "speed_ms": speed(t, vt, g)}))
    return pd.DataFrame(summary), pd.concat(curves, ignore_index=True)


def anchors(fit, frame, flight, settings, status):
    """Twin against the CanSat, one row each. Never filled in without its inputs."""
    rows = []
    rate = flight["descent_rate"] if flight else {"value": None}
    area = canopy_area(settings["canopy_diameter_m"], settings["canopy_area_m2"])
    missing = [f"twin.descent.{k}" for k, v in (("mass_kg", settings["mass_kg"]),
                                                ("drag_coefficient", settings["drag_coefficient"]),
                                                ("area_reference", settings["area_reference"]))
               if v is None]
    if area is None:
        missing.append("twin.descent.canopy_diameter_m (or canopy_area_m2)")
    row = {"anchor": "Descent rate against the twin's own prediction", "quantity": "mean descent speed",
           "unit": "m/s", "measured": np.nan, "twin": np.nan, "difference": np.nan}
    if rate["value"] is None:
        rows.append({**row, "status": "not measured", "note": "no measured descent rate"})
    elif missing:
        rows.append({**row, "measured": rate["value"], "status": "not measured",
                     "note": "input missing: " + ", ".join(missing)})
    else:
        g, density = settings["gravity_ms2"], settings["_density"]
        vt = terminal_speed(settings["mass_kg"], settings["drag_coefficient"] * area, density, g)
        start, end = rate["t_from"] - flight["release_t_s"], rate["t_to"] - flight["release_t_s"]
        predicted = mean_speed(start, end, vt, g)
        difference = rate["value"] - predicted
        rows.append({**row, "measured": rate["value"], "twin": predicted, "difference": difference,
                     "status": "met" if abs(difference) <= settings["residual_flag_ms"] else "not met",
                     "note": f"prediction from configured mass and drag area; limit "
                             f"{settings['residual_flag_ms']:g} m/s"})
    row = {"anchor": "Fitted model against the flight's speeds",
           "quantity": "share of speed samples within the residual limit", "unit": "fraction",
           "measured": np.nan, "twin": np.nan, "difference": np.nan}
    checked = frame["flagged"].dropna().astype(bool) if frame is not None else []
    if status == "prediction_only" or len(checked) < 2:
        rows.append({**row, "status": "not measured",
                     "note": "no drop, or fewer than 2 speed samples"})
    else:
        within = float(1 - checked.mean())
        needed = 1 - settings["max_flagged_share"]
        rows.append({**row, "measured": within, "twin": needed, "difference": within - needed,
                     "status": "met" if within >= needed else "not met",
                     "note": f"{len(checked)} speed samples; model must match at least {needed:.0%}"})
    return pd.DataFrame(rows, columns=C.CSV_COLUMNS["twin_anchors.csv"])


def claims(state):
    """Plain sentences for the dashboard, using only numbers in the state."""
    d = state["descent"]
    can = ["The twin shows how fall speed and fall time change with mass and drag area "
           "(a prediction, not a measurement)."]
    if state["status"] == "fit_supported":
        fit = d["fit"]
        can.append(f"A drag model with terminal speed {fit['terminal_speed_ms']:.2f} ± "
                   f"{fit['terminal_speed_halfwidth_ms']:.2f} m/s (95%) describes the pressure-height "
                   f"record of this drop, from {fit['n']} packets.")
    elif state["status"] == "not_supported":
        can.append("This flight's record is shown as measured. The model is not supported by it.")
    cannot = ["It is not live: the link is one-way (CanSat to ground), so it is a digital shadow "
              "plus a fitted model, not a real-time two-way twin.",
              "It does not know the mass, the canopy size or Cd: those are not measured. Drag area "
              "Cd·A is what a flight can fit, and a Cd needs a stated area reference.",
              "It models still air only: wind, gusts and up or down draughts are not in it.",
              "Heights come from air pressure, packets arrive about once a second with no time "
              "stamp, so release time and speed carry about one packet of uncertainty.",
              "One drop cannot say how the CanSat would fall on another day.",
              "GPS in the packet holds its last fix, so it is never proof of a live position, and "
              "a water landing is likely: recovery is not assumed."]
    return can, cannot


def descent_state(run_id, info, status, reasons, fit, implied, frame, settings, density,
                  density_source, needs, top, top_source, camera_note, built_utc):
    area = canopy_area(settings["canopy_diameter_m"], settings["canopy_area_m2"])
    drag = None
    if implied is not None and settings["mass_kg"] is not None:
        row = implied.iloc[0]
        drag = {"mass_kg": settings["mass_kg"], "drag_area_m2": row.drag_area_m2,
                "low_m2": row.drag_area_low_m2, "high_m2": row.drag_area_high_m2}
    cd = {"value": None, "area_reference": settings["area_reference"],
          "reason": "input missing: twin.descent.mass_kg, canopy area, area_reference"}
    if drag and area and settings["area_reference"]:
        cd = {"value": drag["drag_area_m2"] / area, "area_reference": settings["area_reference"],
              "reason": None}
    flagged = frame["flagged"].dropna().astype(bool) if frame is not None else []
    fit_info = None
    if fit is not None and fit["value"] is not None:
        fit_info = {k: v for k, v in fit.items() if k not in ("residuals_m", "t_s", "height_m", "value")}
        fit_info["flagged_samples"] = int(sum(flagged))
        fit_info["speed_samples"] = int(len(flagged))
    return {
        "status": status, "reasons": reasons, "fit": fit_info,
        "fit_note": None if fit is None or fit["value"] is not None else fit["reason"],
        "points_used": 0 if fit is None else fit["n"],
        "min_points": settings["min_fit_points"],
        "data_source": info["source"] if info else None,
        "air_density": {"value": density, "source": density_source},
        "mass": {"value": settings["mass_kg"],
                 "source": "configured mass_kg" if settings["mass_kg"] is not None
                 else "input missing: twin.descent.mass_kg (candidates are listed, none measured)"},
        "mass_candidates_kg": [m for m, _ in masses(settings)],
        "drag_area": drag if drag else "input missing: twin.descent.mass_kg (drag areas per "
                                       "candidate mass are in the table)",
        "drag_area_per_mass": None if implied is None else implied.to_dict("records"),
        "cd": cd, "curve_height_m": top, "curve_height_source": top_source,
        "residual_flag_ms": settings["residual_flag_ms"],
        "target_images_per_s": None, "camera_note": camera_note,
        "reference_speeds": settings["reference_speeds"],
        "pdr_range_ms": list(settings["_pdr"]), "built_utc": built_utc}


def run_descent_twin(config, run_id=None, table=None, flight=None, info=None):
    """Write the descent twin outputs. With no run, only the prediction table."""
    from datetime import datetime, timezone

    settings = dict(config["twin"]["descent"])
    if not config["twin"]["enabled"]:
        return {"enabled": False}, []
    settings["_pdr"] = config["requirements"]["pdr_descent_ms"]
    density, density_source = air_density(table, flight, settings)
    settings["_density"] = density
    height_list, height_source = heights(info, config, settings)
    prediction = prediction_table(config, settings, density, density_source, height_list,
                                  height_source)
    needs = [f"twin.descent.{key}" for key in ("mass_kg", "canopy_diameter_m", "area_reference",
                                               "drag_coefficient")
             if settings[key] is None and not (key == "canopy_diameter_m" and settings["canopy_area_m2"])]
    if config.get("release_height_m") is None and height_source.startswith("example"):
        needs.append("release_height_m")
    camera, camera_note = camera_table(settings, config["camera"], height_list)

    fit = implied = check = frame = None
    drop = bool(flight and flight.get("detected") and run_id is not None and table is not None)
    if drop:
        fit = fit_run(table, flight, settings)
        if fit["value"] is not None:
            implied = implied_drag_areas(fit, density, settings)
        frame = sample_frame(table, flight, fit, settings)
        check = check_against_measurement(prediction, flight, settings)
    status, reasons = judge(fit, frame, flight if drop else None, settings)
    if status != "fit_supported":
        implied = None  # a drag area from a fit the flight cannot back up is not shown

    if status == "fit_supported":
        top, top_source = fit["release_height_m"], "fitted release height"
    else:
        top, top_source = height_list[-1], height_source
    whatif, curves = whatif_tables(config, settings, density, top, top_source)
    anchor_table = anchors(fit, frame, flight if drop else None, settings, status)

    built = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state = {"schema": "1.0", "run_id": run_id, "built_utc": built, "status": status,
             "status_text": {"fit_supported": "Fit supported by this flight.",
                             "not_supported": "model not supported by this flight",
                             "prediction_only": "No drop in this run: prediction only, not measured."}[status],
             "descent": descent_state(run_id, info, status, reasons, fit, implied, frame, settings,
                                      density, density_source, needs, top, top_source,
                                      camera_note, built),
             "landing": None, "limits": limits(), "needs": needs}
    state["can_claim"], state["cannot_claim"] = claims(state)
    state["descent"]["target_images_per_s"] = config["requirements"]["images_per_s"]

    recorder = Recorder(config, info["inputs"] if info else [], {"twin_descent": {
        k: v for k, v in settings.items() if not k.startswith("_")}})
    run = run_id or "twin"
    recorder.table(prediction, "tables", run, "twin_descent_prediction.csv")
    if camera is not None:
        recorder.table(camera, "tables", run, "twin_descent_camera.csv")
    if check is not None:
        recorder.table(check, "tables", run, "twin_descent_check.csv")
    if implied is not None:
        recorder.table(implied, "tables", run, "twin_descent_drag_area.csv")
    if frame is not None:
        recorder.table(frame, "tables", run, "twin_descent_samples.csv")
    recorder.table(anchor_table, "tables", run, "twin_anchors.csv")
    recorder.figure(prediction_figure(prediction, config, settings), "figures", run,
                    "twin_descent_prediction.png")
    if status == "fit_supported":
        recorder.figure(fit_figure(fit, flight, run, settings), "figures", run,
                        "twin_descent_fit.png")
    recorder.text(report(run_id, fit if status == "fit_supported" or fit is None or fit["value"] is None else fit,
                         implied, check, prediction, camera_note, density, density_source, needs,
                         settings, recorder.version, status, reasons),
                  "tables", run, "twin_descent.md")
    recorder.json(state, "tables", run, "twin_state.json")
    exports = {
        "twin_state.json": state, "twin_anchors.csv": anchor_table,
        "twin_candidates.csv": prediction.reindex(columns=C.CSV_COLUMNS["twin_candidates.csv"]),
        "twin_whatif.csv": whatif, "twin_curves.csv": curves, "twin_flight.csv": frame}
    return {"enabled": True, "prediction": prediction, "fit": fit, "check": check, "needs": needs,
            "density": density, "status": status, "reasons": reasons, "frame": frame,
            "state": state, "exports": exports}, recorder.written
