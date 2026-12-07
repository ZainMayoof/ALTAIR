import altair as alt
import pandas as pd
import streamlit as st

import data
import ui

state = data.get("twin_state.json")
if state is None:
    ui.head("Descent model", "Not produced yet. Run `python -m altair_post twin-descent`, then `export`.")
    st.stop()

descent, status = state["descent"], state["status"]
tone = {"fit_supported": ("model fits this flight", "good"), "not_supported": ("model not supported", "bad")}.get(
    status, ("provisional", "warn"))
ui.head("Descent model", "A simple drag model fitted to the measured fall, with what-if sliders.",
        ui.tag(*tone[:1], state["status_text"], tone[1])
        + ui.tag("not a simulation of the CanSat", "A curve fitted to the pressure-height record, in still air. "
                 "Mass, canopy size and Cd are not measured."))

flight = data.get("twin_flight.csv")
grid, curves = data.get("twin_whatif.csv"), data.get("twin_curves.csv")
landing = state.get("landing")
fit = descent.get("fit") if status == "fit_supported" else None
refs = {r["key"]: r for r in descent["reference_speeds"]}
pdr = descent["pdr_range_ms"]

with st.sidebar:
    st.markdown("### Model")
    if grid is not None:
        masses = sorted(grid["mass_kg"].unique())
        areas = sorted(grid["drag_area_m2"].unique())
        mass = st.select_slider("Mass, kg", masses, value=masses[0], help="Candidate masses from team documents. None is confirmed.")
        area = st.select_slider("Drag area Cd·A, m²", areas, value=areas[len(areas) // 2])
    st.markdown("### Show")
    show_model = st.toggle("Fitted model", value=True, disabled=fit is None)
    show_whatif = st.toggle("What-if curve", value=True, disabled=grid is None)
    show_residuals = st.toggle("Speed residuals", value=False, disabled=fit is None)

# ------------------------------------------------------------------ flight against model
has_flight = flight is not None and not flight.empty
cols = st.columns([8, 4], gap="large")
with cols[0]:
    if not has_flight:
        st.write("No drop in this run: nothing to compare with. Not measured.")
    else:
        layers, legend = [], []
        base = alt.Chart(flight).encode(x=alt.X("t_s:Q", title="Seconds since release"))
        layers.append(base.mark_circle(color=ui.HEIGHT_LINE, size=46).encode(
            y=alt.Y("height_m:Q", title="Height above landing point, m"),
            tooltip=[alt.Tooltip("t_s:Q", format=".1f"), alt.Tooltip("height_m:Q", format=".1f")]))
        if fit and show_model:
            layers.append(base.mark_line(color=ui.NAVY, strokeWidth=2.5).encode(y="model_height_m:Q"))
        if grid is not None and show_whatif:
            line = curves[(curves["mass_kg"] == mass) & (curves["drag_area_m2"] == area)]
            layers.append(alt.Chart(line).mark_line(color=ui.GOLD, strokeDash=[6, 3], strokeWidth=2.5).encode(
                x="t_s:Q", y="height_m:Q"))
        ui.show_chart(alt.layer(*layers).properties(height=360))
        st.html("<div class='key'><span><i style='background:%s'></i>measured</span>%s%s</div>" % (
            ui.HEIGHT_LINE, "<span><i style='background:%s'></i>fitted model</span>" % ui.NAVY if fit and show_model else "",
            "<span><i style='background:%s'></i>what-if (your sliders)</span>" % ui.GOLD if grid is not None and show_whatif else ""))
with cols[1]:
    if grid is not None:
        pick = grid[(grid["mass_kg"] == mass) & (grid["drag_area_m2"] == area)].iloc[0]
        speed = pick["terminal_speed_ms"]
        ui.strip([(f"{speed:.1f}", "m/s", "predicted terminal speed" + ui.tag(
            "prediction", "Not measured. Still air at %.2f kg/m³." % descent["air_density"]["value"], "warn")),
                  (f"{pick['fall_time_s']:.0f}", "s", "fall time"),
                  (f"{pick['images_at_target_rate']:.0f}", "", "images at 2 per second")])
        ui.band(speed, pdr[0], pdr[1], 0, 14, "Predicted speed against the PDR band")
        st.caption(f"Shaded: PDR {pdr[0]:g} to {pdr[1]:g} m/s.")
    if fit:
        ui.strip([(f"{fit['terminal_speed_ms']:.2f}", "m/s", "measured and fitted" + ui.tag(
            f"± {fit['terminal_speed_halfwidth_ms']:.2f}", "95% range. Moving the release by one packet gives "
            f"{fit['release_shift_range_ms'][0]:.2f} to {fit['release_shift_range_ms'][1]:.2f} m/s.", "good"))])

if fit and show_residuals and has_flight:
    speeds = flight.dropna(subset=["speed_residual_ms"])
    limit = descent["residual_flag_ms"]
    dots = alt.Chart(speeds).mark_circle(size=60).encode(
        x=alt.X("t_s:Q", title="Seconds since release"), y=alt.Y("speed_residual_ms:Q", title="Measured minus model, m/s"),
        color=alt.condition(alt.datum.flagged, alt.value("#B0604A"), alt.value(ui.BLUE)),
        tooltip=["t_s", "speed_residual_ms", "flagged"])
    rule = alt.Chart(pd.DataFrame({"y": [-limit, limit]})).mark_rule(strokeDash=[4, 4], color=ui.MUTED).encode(y="y:Q")
    ui.show_chart((dots + rule).properties(height=170))
    st.caption(f"{fit['flagged_samples']} of {fit['speed_samples']} speed samples flagged beyond ±{limit:g} m/s.")

# ------------------------------------------------------------------ the two requirements disagree
st.html("<h2>Which parachute speed?</h2>")
bars = [{"what": "PDR requirement", "lo": pdr[0], "hi": pdr[1]}]
for key, r in refs.items():
    lo, hi = r.get("range_ms") or (r["speed_ms"], r["speed_ms"])
    name = {"cdr_target": "CDR target", "mcr_estimate": "MCR estimate (out of date)"}.get(key, key)
    bars.append({"what": name, "lo": lo, "hi": max(hi, lo + 0.15)})
bars = pd.DataFrame(bars)
rng = alt.Chart(bars).mark_bar(height=14, color="#A9D6CB").encode(
    y=alt.Y("what:N", title=None, sort=None), x=alt.X("lo:Q", title="m/s", scale=alt.Scale(domain=[0, 14])), x2="hi:Q",
    tooltip=["what", "lo", "hi"])
marks = []
if fit:
    marks.append(alt.Chart(pd.DataFrame({"v": [fit["terminal_speed_ms"]]})).mark_rule(color=ui.NAVY, strokeWidth=3).encode(x="v:Q"))
if grid is not None:
    marks.append(alt.Chart(pd.DataFrame({"v": [pick["terminal_speed_ms"]]})).mark_rule(color=ui.GOLD, strokeDash=[6, 3], strokeWidth=3).encode(x="v:Q"))
ui.show_chart(alt.layer(rng, *marks).properties(height=36 * len(bars) + 40))
st.caption("Bars: ranges in team documents. Navy: measured. Gold dashed: your what-if. The documents disagree with each other.")

# ------------------------------------------------------------------ where it lands
st.html("<h2>Where it could land</h2>")
if not landing or landing["status"] != "ok":
    st.write("Not produced: " + ui.escape((landing or {}).get("reason") or "the landing model was not run"))
else:
    summary, cloud = data.get("twin_landing_summary.csv"), data.get("twin_landing_points.csv")
    l, r = st.columns([7, 5], gap="large")
    with l:
        option = st.segmented_control("Parachute", landing["options"], default=landing["options"][0], key="landopt") or landing["options"][0]
        chosen = cloud[cloud["option"] == option]
        heights = sorted(chosen["height_m"].unique())
        height = st.select_slider("Release height, m", heights, value=heights[-1])
        dots = chosen[chosen["height_m"] == height]
        ui.show_chart(alt.Chart(dots).mark_circle(size=14, opacity=.35, color=ui.BLUE).encode(
            x=alt.X("east_m:Q", title="East of release, m"), y=alt.Y("north_m:Q", title="North of release, m"),
            tooltip=["east_m", "north_m"]).properties(height=380))
    with r:
        rows = summary[(summary["option"] == option) & (summary["height_m"] == height)]
        ui.table(["Quantity", "Value"], [[ui.escape(x.quantity), ui.escape((f"{x.value:.1f}" if isinstance(x.value, float) else str(x.value))
                                         + ("" if pd.isna(x.unit) else " " + x.unit))] for x in rows.itertuples()])
        st.html(ui.tag("typical December wind", f"From {landing['hours_used']:,} NASA POWER hours, {landing['samples']:,} samples. Not a forecast.", "warn")
                + (ui.tag("example heights", "Release height is not set, so these are examples, not a plan.", "warn") if landing["example_heights"] else ""))

with st.expander("What this can and cannot claim"):
    a, b = st.columns(2)
    a.markdown("**Can**\n" + "\n".join(f"- {x}" for x in state["can_claim"]))
    b.markdown("**Cannot**\n" + "\n".join(f"- {x}" for x in state["cannot_claim"]))
anchors = data.get("twin_anchors.csv")
if anchors is not None and len(anchors):
    with st.expander("Model against the CanSat"):
        show = lambda v: "not measured" if pd.isna(v) else f"{v:.2f}"
        ui.table(["Check", "Measured", "Model", "Status", "Note"], [[ui.escape(a["anchor"]), show(a["measured"]), show(a["twin"]),
                 ui.escape(a["status"]), ui.escape("" if pd.isna(a["note"]) else a["note"])] for a in anchors.to_dict("records")])
if state["needs"]:
    st.caption("Still to fill in: " + ", ".join(state["needs"]))
