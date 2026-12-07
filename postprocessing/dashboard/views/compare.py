import altair as alt
import pandas as pd
import streamlit as st

import data
import ui
from data import contracts

NAMES = {"cansat": "CanSat", "sentinel2": "Sentinel-2", "landsat": "Landsat"}
ALL = list(contracts.CLASS_IDS)

patches = data.get("scales/index.json")
summary = data.get("comparison/summary.json")
if not patches:
    ui.head("CanSat vs satellite", "Not produced yet: needs drop photos with control points.")
    st.stop()

ui.head("CanSat vs satellite", "The same ground at different pixel sizes. Present-day detail only: no change measured.",
        ui.tag("not change", "The CanSat shows what is inside a satellite pixel today. It does not measure change "
               "and does not validate the change analysis.")
        + (ui.tag("labels partly seeded from satellite", summary["label_warning"], "warn")
           if summary and summary["label_warning"] else ""))

with st.sidebar:
    st.markdown("### View")
    patch = patches[0]
    if len(patches) > 1:
        patch = st.selectbox("Patch", patches, format_func=lambda p: p["caption"])
    cansat = sorted([p for p in patch["panels"] if p["source"] == "cansat"], key=lambda p: p["resolution_m"])
    sats = {p["source"]: p for p in patch["panels"] if p["source"] != "cansat"}
    size = st.select_slider("CanSat pixel size, m", [p["resolution_m"] for p in cansat], value=cansat[0]["resolution_m"],
                            format_func=lambda v: f"{v:g}")
    satellite = st.segmented_control("Compare with", list(sats), default=next(iter(sats), None),
                                     format_func=lambda s: f"{NAMES[s]}, {sats[s]['resolution_m']:g} m") if sats else None
    keep = st.pills("Surfaces", ALL, selection_mode="multi", default=ALL, format_func=contracts.CLASS_LABELS.get)

left_panel = next(p for p in cansat if p["resolution_m"] == size)
right_panel = sats.get(satellite) if satellite else None
a, b = data.get(left_panel["file"]), data.get(right_panel["file"]) if right_panel else None
if a is None:
    st.write("Not produced.")
    st.stop()
focus = keep if len(keep) < len(ALL) else None
if b is not None:
    ui.swipe(ui.enlarge(ui.paint_focus(a, keep=focus), 800), ui.enlarge(ui.paint_focus(b, keep=focus), 800),
             f"CanSat {size:g} m", f"{NAMES[satellite]} {right_panel['resolution_m']:g} m", height=480, pixelated=True)
else:
    st.image(ui.enlarge(ui.paint_focus(a, keep=focus), 800), width="stretch")
ui.class_key([n for n in ALL if n in keep] or ALL)

# ----------------------------------------------------- how the mix changes with pixel size
fractions = data.get("scales/fractions.csv")
left, right = st.columns([7, 5], gap="large")
with left:
    st.markdown("**What each pixel size can see**")
    if fractions is None:
        st.write("Not produced yet.")
    else:
        part = fractions[(fractions["patch_id"] == patch["id"]) & fractions["class"].isin(keep or ALL)].copy()
        part["Source"] = part.apply(lambda r: f"{NAMES.get(r.source, r.source)} {r.resolution_m:g} m", axis=1)
        part["Surface"] = part["class"].map(contracts.CLASS_LABELS)
        order = list(dict.fromkeys(part.sort_values(["source", "resolution_m"])["Source"]))
        names = [n for n in ALL if n in set(part["class"])]
        bars = alt.Chart(part).mark_bar().encode(
            y=alt.Y("Source:N", sort=order, title=None),
            x=alt.X("fraction:Q", title="Share of the patch", axis=alt.Axis(format="%"), stack="zero"),
            color=alt.Color("Surface:N", legend=None, scale=alt.Scale(
                domain=[contracts.CLASS_LABELS[n] for n in names], range=[contracts.CLASS_COLOURS[n] for n in names])),
            tooltip=["Source", "Surface", alt.Tooltip("fraction:Q", title="Share", format=".0%")])
        ui.show_chart(bars.properties(height=34 * len(order) + 30))
        st.caption("A surface that shrinks to nothing as pixels grow has disappeared into its neighbours.")

with right:
    entry = (summary or {}).get("sources", {}).get(satellite) if satellite else None
    st.markdown("**Inside a satellite pixel**")
    if not entry or entry["status"] != "measured":
        why = (entry or {}).get("status", "not produced")
        st.write(f"Not measured: {why}." + (f" {entry['reason']}" if entry and entry.get("reason") else ""))
    else:
        inside = data.get(f"comparison/inside_pixels_{satellite}.csv")
        if inside is not None:
            rows = []
            for r in inside.to_dict("records"):
                for n in ALL:
                    value = r[f"mean_fraction_{n}"]
                    if pd.notna(value) and n in keep:
                        rows.append({"Satellite says": contracts.CLASS_LABELS[r["satellite_class"]] + f" ({r['pixels']:.0f})",
                                     "Surface": contracts.CLASS_LABELS[n], "share": value})
            names = [n for n in ALL if n in keep]
            ui.show_chart(alt.Chart(pd.DataFrame(rows)).mark_bar().encode(
                y=alt.Y("Satellite says:N", title=None),
                x=alt.X("share:Q", title="Mean share found inside", axis=alt.Axis(format="%"), stack="zero"),
                color=alt.Color("Surface:N", legend=None, scale=alt.Scale(
                    domain=[contracts.CLASS_LABELS[n] for n in names], range=[contracts.CLASS_COLOURS[n] for n in names])),
                tooltip=["Satellite says", "Surface", alt.Tooltip("share:Q", format=".0%")]).properties(height=140 + 24 * len(rows) // 6))
        def share(v):
            return "not measured" if v is None else f"{v:.0%}"
        ui.strip([(share(entry["agreement_all"]), "", f"of {entry['pixels']} pixels agree with the satellite class"
                   + ui.tag("shift-sensitive" if entry.get("misregistration_wider_than_difference") else "shift range",
                            f"Shifting the photo by {entry['misregistration_m']:.1f} m moves agreement between "
                            f"{share(entry['agreement_range_all'][0])} and {share(entry['agreement_range_all'][1])}."
                            if entry.get("agreement_range_all") else "", "warn"))])

# ----------------------------------------------------- the rest, on request
if summary:
    with st.expander("Purity, agreement matrix and dates"):
        for source, entry in summary["sources"].items():
            if entry["status"] != "measured":
                st.write(f"**{NAMES[source]}**: {entry['status']}.")
                continue
            st.markdown(f"**{NAMES[source]}**")
            purity = data.get(f"comparison/purity_summary_{source}.csv")
            if purity is not None:
                ui.table(["Satellite class", "Pixels", "Nearly pure (90% or more)", "Mixed (under 50%)"],
                         [[ui.swatch(r.satellite_class), f"{r.pixels:.0f}",
                           "not measured" if pd.isna(r.share_pure) else f"{r.share_pure:.0%}",
                           "not measured" if pd.isna(r.share_mixed) else f"{r.share_mixed:.0%}"] for r in purity.itertuples()])
            matrix = data.get(f"comparison/agreement_{source}.csv")
            if matrix is not None:
                ui.table(["Satellite class", "Pixels"] + [contracts.CLASS_LABELS[n] for n in ALL],
                         [[ui.swatch(r["satellite_class"]), f"{r['pixels']:.0f}"] + [
                             "not measured" if pd.isna(r[f"pct_{n}"]) else f"{r[f'pct_{n}']:.0f}%" for n in ALL]
                          for _, r in matrix.iterrows()])
            if entry.get("scene_dates"):
                st.caption(f"Satellite map: {entry['scenes']} scenes, {entry['scene_dates'][0]} to {entry['scene_dates'][1]}; "
                           f"drop was {entry['gap_days'][0]} to {entry['gap_days'][1]} days later.")
        human = summary.get("human_only")
        if human and human["status"] == "measured":
            st.write(f"Hand-labels-only model, {human['images']} images: {human['agreement_all']:.0%} agreement.")
        for text in summary["notes"]:
            st.caption(text)
