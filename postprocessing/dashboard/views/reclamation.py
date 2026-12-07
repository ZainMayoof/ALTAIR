import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
from PIL import Image

import data
import ui
from data import contracts

SAT = ["water", "built_up", "bare_reclaimed", "vegetation"]
ARROW = "→"


def pair(area, kind):
    return data.map_entry(area, "before", kind), data.map_entry(area, "after", kind)


has_control = data.map_entry("control", "before", "classes") is not None
matrix = data.get("change_matrix.csv")
series = data.get("area_timeseries.csv")

# ------------------------------------------------------------------ controls (left rail)
with st.sidebar:
    st.markdown("### View")
    area = st.segmented_control("Area", ["study", "control"] if has_control else ["study"], default="study",
                                format_func=lambda a: {"study": "Study area", "control": "Control area"}[a]) or "study"
    layer = st.segmented_control("Picture", ["classes", "true_colour"], default="classes",
                                 format_func=lambda a: "Classes" if a == "classes" else "True colour") or "classes"
    keep = st.pills("Show surfaces", SAT, selection_mode="multi", default=SAT,
                    format_func=lambda n: contracts.CLASS_LABELS[n])
    st.markdown("### Focus on a change")
    options = ["None"]
    if matrix is not None:
        rows = matrix[(matrix["aoi"] == area) & (matrix["from_class"] != matrix["to_class"])
                      & (matrix["area_ha"] > 0)].sort_values("area_ha", ascending=False)
        options += [f"{contracts.CLASS_LABELS[r.from_class]} {ARROW} {contracts.CLASS_LABELS[r.to_class]}"
                    f"  ({r.area_ha:,.0f} ha)" for r in rows.itertuples()]
    pick = st.selectbox("Pixels that changed", options, label_visibility="collapsed")
    hatch = False
    if area == "study" and data.map_entry("study", "either", "sometimes_water") is not None:
        hatch = st.toggle("Hatch shallow water", value=False,
                          help="Ground that was water in some satellite scenes and land in others "
                               "(0.2 to 0.8 of scenes). Changes inside it may be tide, not reclamation.")

classes_b, classes_a = pair(area, "classes")
colour_b, colour_a = pair(area, "true_colour")
if classes_b is None or classes_a is None:
    ui.head("Reclamation", "Not produced yet.")
    st.write("Run `python -m altair_post change`, then `export`.")
    st.stop()

epoch_b, epoch_a = classes_b[0]["epoch_label"], classes_a[0]["epoch_label"]
provisional = "provisional" in epoch_a
ui.head("Reclamation", f"{epoch_b.replace(' (provisional)', '')} against {epoch_a.replace(' (provisional)', '')}",
        ui.tag("epochs provisional", "The before and after periods have not been approved yet.", "warn")
        if provisional else "")

# ------------------------------------------------------------------ the map
focus_mask = None
if pick != "None":
    label = pick.split("  (")[0]
    for r in rows.itertuples():
        if f"{contracts.CLASS_LABELS[r.from_class]} {ARROW} {contracts.CLASS_LABELS[r.to_class]}" == label:
            focus_mask = ((classes_b[1] == contracts.CLASS_IDS[r.from_class])
                          & (classes_a[1] == contracts.CLASS_IDS[r.to_class]))
shallow = data.map_entry("study", "either", "sometimes_water") if hatch else None


def render(classes, colour):
    classes_array = np.asarray(classes[1])
    wide = 1000
    big = ui.smooth_classes(classes_array, wide)
    size = (big.shape[1], big.shape[0])
    focus = np.ones(classes_array.shape, bool)
    if len(keep) < len(SAT):
        focus &= np.isin(classes_array, [contracts.CLASS_IDS[n] for n in keep])
    if focus_mask is not None:
        focus &= focus_mask
    partial = not focus.all()
    soft = ui.soft_mask(focus, size) if partial else np.ones(big.shape[:2])
    if layer == "classes" or colour is None:
        base = ui.paint(big)
    else:
        base = ui.smooth(Image.fromarray(colour[1][:, :, :3]), size[0]).resize(size)
    if partial:
        # a change focus gets a gold edge so it can be found on the photo
        image = ui.focus_picture(base, soft, accent=ui.GOLD if focus_mask is not None else None)
    else:
        image = base
    if shallow is not None:
        array = np.asarray(image.convert("RGB")).copy()
        wet = ui.soft_mask(shallow[1] > 0, size) > 0.5
        stripes = (np.add.outer(np.arange(size[1]), np.arange(size[0])) % 11) < 3
        array[wet & stripes] = [16, 28, 54]
        image = Image.fromarray(array)
    return image


ui.swipe(render(classes_b, colour_b), render(classes_a, colour_a), epoch_b.split(" ")[0], epoch_a.split(" ")[0],
         height=640, pixelated=False)
if layer == "classes":
    ui.class_key([n for n in SAT if n in keep] or SAT)
if pick != "None":
    st.caption(f"Showing only pixels that went {pick.split('  (')[0].lower()}. Choose None to clear.")

# ------------------------------------------------------------------ numbers
left, right = st.columns([6, 5], gap="large")
with left:
    st.markdown("**Area through time**")
    if series is None or not (series["aoi"] == area).any():
        st.write("Not produced yet.")
    else:
        frame = series[series["aoi"] == area].copy()
        frame["Surface"] = frame["class"].map(contracts.CLASS_LABELS)
        frame = frame[frame["class"].isin(keep or SAT)]
        names = [n for n in SAT if n in set(frame["class"])]
        colour = alt.Color("Surface:N", scale=alt.Scale(domain=[contracts.CLASS_LABELS[n] for n in names],
                                                         range=[contracts.CLASS_COLOURS[n] for n in names]), legend=None)
        base = alt.Chart(frame).encode(
            x=alt.X("year:Q", title=None, scale=alt.Scale(zero=False, nice=False, padding=8),
                    axis=alt.Axis(format="d", grid=False)), color=colour)
        hover = alt.selection_point(fields=["year"], nearest=True, on="pointerover", empty=False, clear="pointerout")
        dots = base.mark_circle(size=46).encode(
            y=alt.Y("area_ha:Q", title="Hectares"),
            opacity=alt.condition(hover, alt.value(1), alt.value(.8)),
            tooltip=[alt.Tooltip("year:Q", title="Year", format="d"), "Surface:N",
                     alt.Tooltip("area_ha:Q", title="Hectares", format=",.0f"),
                     alt.Tooltip("n_scenes:Q", title="Scenes")]).add_params(hover)
        bands = base.mark_errorbar(thickness=1.3).encode(y="ci_low:Q", y2="ci_high:Q")
        ui.show_chart((bands + dots).properties(height=300))
with right:
    st.markdown("**What turned into what** (hectares)")
    if matrix is None or not (matrix["aoi"] == area).any():
        st.write("Not produced yet.")
    else:
        grid = matrix[matrix["aoi"] == area].copy()
        grid["From"] = grid["from_class"].map(contracts.CLASS_LABELS)
        grid["To"] = grid["to_class"].map(contracts.CLASS_LABELS)
        order = [contracts.CLASS_LABELS[n] for n in SAT]
        grid["Chosen"] = grid.apply(lambda r: pick.startswith(f"{r.From} {ARROW} {r.To}"), axis=1)
        heat = alt.Chart(grid).mark_rect(stroke="#fff").encode(
            x=alt.X("To:N", sort=order, title="Became", axis=alt.Axis(labelAngle=0, labelFontSize=11)),
            y=alt.Y("From:N", sort=order, title="Was"),
            color=alt.Color("area_ha:Q", scale=alt.Scale(scheme="blues", type="sqrt"), legend=None),
            tooltip=["From", "To", alt.Tooltip("area_ha:Q", title="Hectares", format=",.0f"),
                     alt.Tooltip("ci_low:Q", title="Low", format=",.0f"), alt.Tooltip("ci_high:Q", title="High", format=",.0f")])
        text = alt.Chart(grid).mark_text(fontSize=12).encode(
            x=alt.X("To:N", sort=order), y=alt.Y("From:N", sort=order),
            text=alt.Text("area_ha:Q", format=",.0f"),
            color=alt.condition(alt.datum.area_ha > 150, alt.value("#fff"), alt.value(ui.NAVY)))
        outline = alt.Chart(grid[grid["Chosen"]]).mark_rect(fill=None, stroke=ui.GOLD, strokeWidth=3).encode(
            x=alt.X("To:N", sort=order), y=alt.Y("From:N", sort=order))
        ui.show_chart((heat + text + outline).properties(height=300))

# ------------------------------------------------------------------ the rest, closed until wanted
if area == "study":
    spots, spread = data.get("coast_sometimes_water.csv"), data.get("coast_yearly_spread.csv")
    if spots is not None or spread is not None:
        with st.expander("Tide and shallow water"):
            if spots is not None:
                values = dict(zip(spots["quantity"], spots["value"]))
                share = values.get("of which inside sometimes-water in either epoch (%)")
                ui.strip([(f"{values.get('sometimes-water area, after epoch (ha)', float('nan')):.0f}", "ha",
                           "shallow ground, recent epoch"),
                          ("not measured" if share is None or pd.isna(share) else f"{share:.0f}", "" if share is None or pd.isna(share) else "%",
                           "of the water-to-land change lies inside it")])
            if spread is not None:
                base = alt.Chart(spread).encode(x=alt.X("year:Q", title=None, axis=alt.Axis(format="d", grid=False),
                                                        scale=alt.Scale(zero=False, nice=False)))
                ui.show_chart((base.mark_area(opacity=.3, color="#56B4E9").encode(
                    y=alt.Y("water_pct_min:Q", title="Water, % of area"), y2="water_pct_max:Q")
                    + base.mark_line(color="#0072B2", point=True).encode(y="water_pct_median:Q")).properties(height=200))
            coast = data.get("coast.json")
            if coast is not None:
                st.caption("Tide heights: " + coast["tide_note"])

accuracy = data.get("accuracy.csv")
if accuracy is not None:
    with st.expander("How far to trust the maps"):
        def show(v):
            return "not measured" if pd.isna(v) else f"{v:.2f}"
        for reference, heading in [("human_labels", "Accuracy against points we labelled"),
                                   ("worldcover", "Agreement with ESA WorldCover (not accuracy)")]:
            part = accuracy[accuracy["reference"] == reference]
            st.markdown(f"**{heading}**")
            if part.empty:
                st.write("Not measured yet." if reference == "human_labels" else "Not produced.")
                continue
            ui.table(["Period", "Method", "Surface", "Precision", "Recall", "F1", "Points", "Overall", "Kappa"], [
                [ui.escape(r.epoch), ui.escape(r.method), ui.swatch(r[2]), show(r.precision), show(r.recall),
                 show(r.f1), f"{r.support:.0f}", show(r.overall_accuracy), show(r.kappa)]
                for r in part.itertuples(index=False)])

for entry in (classes_b[0], classes_a[0]):
    pass
with st.expander("Satellite scenes used"):
    for entry in (classes_b[0], classes_a[0]):
        st.write(f"**{entry['epoch_label']}**: {len(entry['scene_dates'])} {entry['sensor']} scenes, "
                 f"{entry['pixel_size_m']:g} m pixels.")
        st.caption(", ".join(entry["scene_dates"]))
ui.help_popover("**Classes** come from a random forest trained on ESA WorldCover labels, applied to "
                "median Landsat images of each period. The 95% ranges cover which scenes were used, not "
                "classification error, which has not been measured against hand-labelled points. "
                "Telling built-up from bare ground apart is much less reliable than telling land from water.")
