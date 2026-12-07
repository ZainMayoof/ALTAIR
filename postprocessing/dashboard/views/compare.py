import altair as alt
import numpy as np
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
    ui.head("Drop imagery vs satellite", "Not produced yet: needs drop photos with control points.")
    st.stop()

ui.head("Drop imagery vs satellite", "",
        ui.tag("drop day only", "The CanSat photo shows what is inside a satellite pixel on the day of the drop. "
               "It does not measure change over the years and does not validate the reclamation analysis.")
        + (ui.tag("labels partly seeded from satellite", summary["label_warning"], "warn")
           if summary and summary["label_warning"] else ""))

with st.sidebar:
    st.markdown("### View")
    patch = patches[0]
    if len(patches) > 1:
        patch = st.selectbox("Patch", patches, format_func=lambda p: p["caption"])
    cansat = sorted([p for p in patch["panels"] if p["source"] == "cansat"], key=lambda p: p["resolution_m"])
    sats = {p["source"]: p for p in patch["panels"] if p["source"] != "cansat"}
    satellite = next(iter(sats), None)
    if len(sats) > 1:
        satellite = st.segmented_control("Compare with", list(sats), default=satellite, format_func=NAMES.get, key="cmp_sat") or satellite
    mode = st.segmented_control("Colour the grid by", ["satellite", "cansat", "agreement", "mixed"], default="satellite",
                                format_func={"satellite": "Satellite class", "cansat": "CanSat main class",
                                             "agreement": "Agreement", "mixed": "How mixed"}.get, key="cmp_mode") or "satellite"
    keep = st.pills("Surfaces", ALL, selection_mode="multi", default=ALL, format_func=contracts.CLASS_LABELS.get)


ID_NAME = {v: k for k, v in contracts.CLASS_IDS.items()}
COLOUR = {contracts.CLASS_LABELS[n]: contracts.CLASS_COLOURS[n] for n in ALL}


def pixel_table(sat, fine):
    """One row per satellite pixel: what the satellite says and what the CanSat map holds inside it."""
    sat, fine = np.asarray(sat), np.asarray(fine)
    rows_, cols_ = sat.shape
    factor = fine.shape[0] // rows_
    if factor < 1 or fine.shape != (rows_ * factor, cols_ * factor):
        return None, factor
    out = []
    for r in range(rows_):
        for c in range(cols_):
            block = fine[r * factor:(r + 1) * factor, c * factor:(c + 1) * factor]
            valid = block > 0
            row = {"col": c, "row": r, "coverage": float(valid.mean()),
                   "Satellite says": contracts.CLASS_LABELS[ID_NAME[int(sat[r, c])]] if sat[r, c] in ID_NAME else "no data"}
            counts = {n: int((block == contracts.CLASS_IDS[n]).sum()) for n in ALL}
            total = sum(counts.values())
            for n in ALL:
                row[n] = counts[n] / total if total else 0.0
            if total:
                best = max(counts, key=counts.get)
                row["CanSat says"] = contracts.CLASS_LABELS[best]
                row["purity"] = counts[best] / total
                row["Agreement"] = "agree" if row["Satellite says"] == row["CanSat says"] else "differ"
            else:
                row["CanSat says"], row["purity"], row["Agreement"] = "no photo", None, "no photo"
            out.append(row)
    return pd.DataFrame(out), factor


sat_panel = sats.get(satellite) if satellite else None
fine_panel = next((p for p in cansat if p["resolution_m"] == 0.5), None)
sat_map = data.get(sat_panel["file"]) if sat_panel else None
fine_map = data.get(fine_panel["file"]) if fine_panel else None
table = factor = None
if sat_map is not None and fine_map is not None:
    table, factor = pixel_table(sat_map, fine_map)
src = (summary or {}).get("sources", {}).get(satellite, {}) if satellite else {}

if table is None:
    st.write("Not measured: the CanSat map and the satellite map are not on the same grid for this satellite.")
else:
    usable = table[table["coverage"] >= 0.5]
    if "cmp_pick" not in st.session_state or st.session_state["cmp_pick"] not in set(zip(usable["col"], usable["row"])):
        best = usable.sort_values("purity").iloc[0] if len(usable) else table.iloc[0]
        st.session_state["cmp_pick"] = (int(best["col"]), int(best["row"]))
    left, right = st.columns([6, 5], gap="large")
    with left:
        view = table.copy()
        view["shown"] = {"satellite": view["Satellite says"], "cansat": view["CanSat says"],
                         "agreement": view["Agreement"], "mixed": view["purity"]}[mode]
        faded = ~view["Satellite says"].isin([contracts.CLASS_LABELS[n] for n in keep]) | (view["coverage"] < 0.5)
        view["opacity"] = np.where(faded, 0.25, 1.0)
        view["label"] = view["purity"].map(lambda v: "" if pd.isna(v) else f"{v:.0%}")
        pick = alt.selection_point(name="pick", fields=["col", "row"], on="click")
        if mode in ("satellite", "cansat"):
            colour = alt.Color("shown:N", legend=None, scale=alt.Scale(domain=list(COLOUR), range=list(COLOUR.values())))
        elif mode == "agreement":
            colour = alt.Color("shown:N", legend=None, scale=alt.Scale(
                domain=["agree", "differ", "no photo"], range=["#2E8577", "#B0604A", "#E3E7EE"]))
        else:
            colour = alt.Color("shown:Q", legend=None, scale=alt.Scale(domain=[0.3, 1], range=["#B0604A", "#F4EFE3", "#1D5D90"]))
        sel_col, sel_row = st.session_state["cmp_pick"]
        view["chosen"] = (view["col"] == sel_col) & (view["row"] == sel_row)
        grid = alt.Chart(view).encode(
            x=alt.X("col:O", axis=None), y=alt.Y("row:O", axis=None),
            tooltip=[alt.Tooltip("Satellite says:N", title="Satellite class"), alt.Tooltip("CanSat says:N", title="CanSat main class"),
                     alt.Tooltip("purity:Q", title="CanSat main class covers", format=".0%")])
        cells = grid.mark_rect(stroke="white", strokeWidth=2).encode(color=colour, opacity=alt.Opacity("opacity:Q", legend=None)).add_params(pick)
        outline = grid.mark_rect(fill=None, stroke=ui.GOLD, strokeWidth=5).encode(
            strokeOpacity=alt.condition("datum.chosen", alt.value(1), alt.value(0)))
        text = grid.mark_text(fontSize=13, fontWeight="bold", color="white").encode(text="label:N", opacity=alt.value(0.9)) if mode == "mixed" else None
        chart = alt.layer(*[c for c in (cells, outline, text) if c is not None]).properties(
            height=60 * (int(table["row"].max()) + 1) + 20)
        event = st.altair_chart(ui.style_chart(chart), theme=None, on_select="rerun", selection_mode="pick",
                                key="cmp_grid", width="stretch")
        picked = (event.selection or {}).get("pick") if event is not None else None
        if picked:
            new = (int(picked[0]["col"]), int(picked[0]["row"]))
            if new != st.session_state["cmp_pick"]:
                st.session_state["cmp_pick"] = new
                st.rerun()
        if mode in ("satellite", "cansat"):
            ui.class_key([n for n in ALL if n in keep] or ALL)
    with right:
        c, r = st.session_state["cmp_pick"]
        row = table[(table["col"] == c) & (table["row"] == r)].iloc[0]
        block = np.asarray(fine_map)[r * factor:(r + 1) * factor, c * factor:(c + 1) * factor]
        zoom = ui.smooth_classes(block, 480)
        st.image(ui.paint_focus(zoom, keep=keep if len(keep) < len(ALL) else None), width="stretch")
        mix = pd.DataFrame([{"Surface": contracts.CLASS_LABELS[n], "share": row[n]} for n in ALL if row[n] > 0 and n in keep])
        top = " · ".join(f"{m.Surface} {m.share:.0%}" for m in mix.sort_values("share", ascending=False).itertuples()) or "no photo here"
        sw = contracts.CLASS_COLOURS[ID_NAME[int(np.asarray(sat_map)[r, c])]] if int(np.asarray(sat_map)[r, c]) in ID_NAME else "#ccc"
        st.html(f"<p class='sentence' style='font-size:1.1rem;margin:.6rem 0 .2rem'>Satellite: <b style='border-bottom:4px solid {sw}'>{row['Satellite says']}</b></p>"
                f"<p class='sentence' style='font-size:1.1rem;margin:.1rem 0'>CanSat inside it: {top}</p>")
        if len(mix):
            ui.show_chart(alt.Chart(mix).mark_bar().encode(
                x=alt.X("share:Q", axis=None, stack="zero"), color=alt.Color("Surface:N", legend=None, scale=alt.Scale(
                    domain=list(mix["Surface"]), range=[COLOUR[x] for x in mix["Surface"]])),
                tooltip=["Surface", alt.Tooltip("share:Q", format=".0%")]).properties(height=34))
    if src.get("agreement_all") is not None:
        share = lambda v: "not measured" if v is None else f"{v:.0%}"
        ui.strip([(share(src["agreement_all"]), "", f"of satellite squares are labelled the same surface by both maps"
                   + ui.tag("shift-sensitive" if src.get("misregistration_wider_than_difference") else f"photo position ± {src['misregistration_m']:.0f} m",
                            f"Shifting the photo by {src['misregistration_m']:.1f} m moves agreement between "
                            f"{share(src['agreement_range_all'][0])} and {share(src['agreement_range_all'][1])}."
                            if src.get("agreement_range_all") else "", "warn")),
                  (f"{(usable['purity'] < 0.9).sum()}", f"of {len(usable)}", "squares hold a mix of surfaces")], small=True)
    elif src.get("status") and src["status"] != "measured":
        st.write(f"Not measured: {src['status']}." + (f" {src['reason']}" if src.get("reason") else ""))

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
