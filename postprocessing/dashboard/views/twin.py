import altair as alt
import pandas as pd
import streamlit as st

import data
import ui

ui.shore()
st.title("Digital twin of the descent")
st.write("A model of how the CanSat falls under its parachute, fitted to what the pressure "
         "sensor measured. The radio link only goes from the CanSat to the ground, so this is "
         "a digital shadow plus a fitted model with what-if sliders. It is not a live, "
         "two-way twin.")

state = data.get("twin_state.json")
if state is None:
    st.write("Not produced yet. Run `python -m altair_post twin-descent` "
             "(add `--run <run_id>` for a drop), then `python -m altair_post export`.")
    st.stop()

descent = state["descent"]
status = state["status"]

if status == "fit_supported":
    st.success(state["status_text"])
elif status == "not_supported":
    st.error("Model not supported by this flight. The measured heights are shown below "
             "without a model curve.")
    for reason in descent["reasons"]:
        ui.note(ui.escape(reason))
else:
    st.info(state["status_text"])

left, right = st.columns(2, gap="large")
with left:
    st.markdown("**What this can claim**")
    for line in state["can_claim"]:
        st.markdown(f"- {line}")
with right:
    st.markdown("**What this cannot claim**")
    for line in state["cannot_claim"]:
        st.markdown(f"- {line}")

# ------------------------------------------------------------------ the flight
st.header("Flight against model")
frame = data.get("twin_flight.csv")
if frame is None or frame.empty:
    st.write("No drop in this run, so there is no flight to compare with. Not measured.")
else:
    n = descent["points_used"]
    st.write(f"{n} packets between release and landing are used. "
             f"Speeds are between consecutive packets (about 1 s apart).")
    fitted = frame["model_height_m"].notna().any() and status == "fit_supported"
    base = alt.Chart(frame).encode(x=alt.X("t_s:Q", title="Seconds since release"))
    points = base.mark_circle(color=ui.HEIGHT_LINE, size=40).encode(
        y=alt.Y("height_m:Q", title="Height above landing point, m"),
        tooltip=["t_s", "height_m"])
    chart = points
    if fitted:
        chart = points + base.mark_line(color=ui.NAVY).encode(y="model_height_m:Q")
    ui.show_chart(chart.properties(height=280))
    if fitted:
        fit = descent["fit"]
        st.write(f"Terminal speed {fit['terminal_speed_ms']:.2f} ± "
                 f"{fit['terminal_speed_halfwidth_ms']:.2f} m/s (95%), fitted release height "
                 f"{fit['release_height_m']:.0f} m. Moving the release time by one packet "
                 f"changes the speed to {fit['release_shift_range_ms'][0]:.2f} to "
                 f"{fit['release_shift_range_ms'][1]:.2f} m/s.")
        speeds = frame.dropna(subset=["speed_residual_ms"])
        if len(speeds):
            limit = descent["residual_flag_ms"]
            st.markdown(f"**Speed residuals** (measured minus model; flagged beyond ±{limit:g} m/s)")
            bars = alt.Chart(speeds).mark_circle(size=50).encode(
                x=alt.X("t_s:Q", title="Seconds since release"),
                y=alt.Y("speed_residual_ms:Q", title="m/s"),
                color=alt.condition(alt.datum.flagged, alt.value("#B0604A"), alt.value(ui.BLUE)),
                tooltip=["t_s", "speed_residual_ms", "flagged"])
            rule = alt.Chart(pd.DataFrame({"y": [-limit, limit]})).mark_rule(
                strokeDash=[4, 4], color=ui.MUTED).encode(y="y:Q")
            ui.show_chart((bars + rule).properties(height=180))
            st.write(f"{descent['fit']['flagged_samples']} of {descent['fit']['speed_samples']} "
                     "speed samples are flagged.")
        rows = descent.get("drag_area_per_mass")
        if rows:
            st.markdown("**Drag area Cd·A each candidate mass would need** (none of the masses is confirmed)")
            ui.table(["Mass, kg", "Cd·A, m²", "95% range, m²"],
                     [[f"{r['mass_kg']:g}", f"{r['drag_area_m2']:.3f}",
                       f"{r['drag_area_low_m2']:.3f} to {r['drag_area_high_m2']:.3f}"] for r in rows])
        cd = descent["cd"]
        if cd["value"] is None:
            ui.note("Cd not quoted: " + ui.escape(cd["reason"] or "") + ". A Cd is only meaningful "
                    "with a stated area reference (projected or flat).")

# ---------------------------------------------------------------- the anchors
anchors = data.get("twin_anchors.csv")
if anchors is not None and len(anchors):
    st.header("Twin against the CanSat")
    rows = []
    for a in anchors.to_dict("records"):
        shown = lambda v: "not measured" if pd.isna(v) else f"{v:.2f}"
        rows.append([ui.escape(a["anchor"]), shown(a["measured"]), shown(a["twin"]),
                     ui.escape(a["status"]), ui.escape("" if pd.isna(a["note"]) else a["note"])])
    ui.table(["Check", "Measured", "Twin", "Status", "Note"], rows)

# ------------------------------------------------------------- where it lands
st.header("Where it could land")
landing = state.get("landing")
if not landing or landing["status"] != "ok":
    reason = (landing or {}).get("reason") or "the landing twin was not run"
    st.write("Not produced: " + ui.escape(reason))
else:
    summary, cloud = data.get("twin_landing_summary.csv"), data.get("twin_landing_points.csv")
    st.write(f"Wind drift during the fall, from {landing['hours_used']:,} NASA POWER hours "
             f"({landing['years'][0]} to {landing['years'][1]} Decembers, local "
             f"{landing['window_local'][0]} to {landing['window_local'][1]}), "
             f"{landing['samples']:,} samples. Typical December wind, not a forecast.")
    if landing["example_heights"]:
        ui.note("Release height is not set, so these are example heights, not a plan. "
                + ui.escape(landing["shares_reason"] or ""))
    option = st.selectbox("Parachute", landing["options"])
    chosen = cloud[cloud["option"] == option]
    height = st.select_slider("Release height, m", options=sorted(chosen["height_m"].unique()),
                              value=sorted(chosen["height_m"].unique())[-1])
    dots = chosen[chosen["height_m"] == height]
    scatter = alt.Chart(dots).mark_circle(size=12, opacity=0.35, color=ui.BLUE).encode(
        x=alt.X("east_m:Q", title="East of the release point, m"),
        y=alt.Y("north_m:Q", title="North of the release point, m"),
        tooltip=["east_m", "north_m"]).properties(height=380)
    ui.show_chart(scatter)
    rows = summary[(summary["option"] == option) & (summary["height_m"] == height)]
    ui.table(["Quantity", "Value", "Unit"],
             [[ui.escape(r.quantity), ui.escape(f"{r.value:.2f}" if isinstance(r.value, float) else str(r.value)),
               ui.escape("" if pd.isna(r.unit) else r.unit)] for r in rows.itertuples()])
    wind = summary[summary["option"] == "wind data"]
    for r in wind.itertuples():
        if "shear" in r.quantity:
            ui.note(ui.escape(f"Data check: {r.quantity} is {r.value}. {r.note}."))
    for line in landing["limits"]:
        ui.note(ui.escape(line))

# ---------------------------------------------------------------- what if
st.header("What if")
st.write("Prediction, not measured. Pick a mass and a drag area and the model shows how that "
         "parachute would fall from the height below.")
grid, curves = data.get("twin_whatif.csv"), data.get("twin_curves.csv")
if grid is None or curves is None:
    st.write("Not produced yet.")
else:
    masses = sorted(grid["mass_kg"].unique())
    areas = sorted(grid["drag_area_m2"].unique())
    mass = st.select_slider("Mass, kg (candidates, none confirmed)", options=masses, value=masses[0])
    area = st.select_slider("Drag area Cd·A, m²", options=areas, value=areas[len(areas) // 2])
    pick = grid[(grid["mass_kg"] == mass) & (grid["drag_area_m2"] == area)].iloc[0]
    line = curves[(curves["mass_kg"] == mass) & (curves["drag_area_m2"] == area)]
    a, b, c = st.columns(3)
    a.metric("Terminal speed", f"{pick['terminal_speed_ms']:.1f} m/s")
    b.metric("Fall time", f"{pick['fall_time_s']:.0f} s")
    c.metric("Images at the target rate", f"{pick['images_at_target_rate']:.0f}")
    source = descent["curve_height_source"]
    st.write(f"Height {pick['height_m']:.0f} m ({source}).")
    ui.show_chart(alt.Chart(line).mark_line(color=ui.BLUE).encode(
        x=alt.X("t_s:Q", title="Seconds since release"),
        y=alt.Y("height_m:Q", title="Height, m")).properties(height=220))
    cdr = next(r for r in descent["reference_speeds"] if r["key"] == "cdr_target")["range_ms"]
    pdr = descent["pdr_range_ms"]
    ui.note(f"Requirement {pdr[0]:g} to {pdr[1]:g} m/s (PDR); CDR target {cdr[0]:g} to "
            f"{cdr[1]:g} m/s. The air is assumed still at "
            f"{descent['air_density']['value']:.2f} kg/m³ ({ui.escape(descent['air_density']['source'])}).")

candidates = data.get("twin_candidates.csv")
if candidates is not None:
    st.header("Candidate masses and drag areas from team documents")
    st.write("Examples only. None of these values was measured.")
    shown = candidates.drop_duplicates(["mass_kg", "drag_option"])
    ui.table(["Mass, kg", "Drag area used", "Cd·A, m²", "Terminal speed, m/s"],
             [[f"{r.mass_kg:g}", ui.escape(r.drag_option), f"{r.drag_area_m2:.3f}",
               f"{r.terminal_speed_ms:.2f}"] for r in shown.itertuples()])

if state["needs"]:
    ui.note("Still to fill in: " + ui.escape(", ".join(state["needs"])))
