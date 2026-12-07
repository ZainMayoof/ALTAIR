import pandas as pd
import streamlit as st

import data
import ui
from data import contracts

ui.shore()
st.title("CanSat detail against satellite detail")
st.write("The same ground at different pixel sizes. The satellites show what changed over the "
         "years. The CanSat shows present-day detail only: it does not measure change and it does "
         "not validate the change analysis. It shows what a single satellite pixel contains. "
         "The satellite map has four classes; the CanSat map also has shade and "
         "glare or unclear.")

patches = data.get("scales/index.json")
if not patches:
    st.write("Not produced yet. This needs drop photos with control points. Run "
             "`python -m altair_post gcp --run <run_id> --file <photo>`, then "
             "`python -m altair_post all --run <run_id>`.")
    st.stop()

patch = patches[0]
if len(patches) > 1:
    patch = st.selectbox("Patch", patches, format_func=lambda p: p["caption"])
st.markdown(f"**{patch['caption']}**")

for start in range(0, len(patch["panels"]), 3):
    for column, panel in zip(st.columns(3, gap="medium"), patch["panels"][start:start + 3]):
        classes = data.get(panel["file"])
        column.markdown(f"**{panel['label']}**")
        if classes is None:
            column.write("Not produced.")
            continue
        column.image(ui.enlarge(ui.paint(classes), 420), width="stretch")
ui.class_key()

st.header("Share of each surface")
fractions = data.get("scales/fractions.csv")
if fractions is None:
    st.write("Not produced yet. Run `python -m altair_post export --run <run_id>`.")
else:
    part = fractions[fractions["patch_id"] == patch["id"]]
    names = {"cansat": "CanSat", "sentinel2": "Sentinel-2", "landsat": "Landsat"}
    rows = []
    for (source, size), group in part.groupby(["source", "resolution_m"], sort=False):
        share = dict(zip(group["class"], group["fraction"]))
        rows.append([f"{names.get(source, source)}, {size:g} m"]
                    + [f"{share[n]:.0%}" if n in share else "not measured"
                       for n in contracts.CLASS_IDS])
    ui.table(["Source"] + [contracts.CLASS_LABELS[n] for n in contracts.CLASS_IDS], rows)
    ui.note("Satellite panels cover whole satellite pixels, so their edges extend a little beyond "
            "the photo.")

# ---------------------------------------------------------------- agreement with the satellite map
summary = data.get("comparison/summary.json")
st.header("What is inside a satellite pixel")
if summary is None:
    st.write("Not produced yet. This needs drop photos with control points and a run of "
             "`python -m altair_post all --run <run_id>`.")
    st.stop()

if summary["label_warning"]:
    st.warning(summary["label_warning"])
if summary["drop_date"]:
    st.write(f"Drop date: {summary['drop_date']}.")

NAMES = {"sentinel2": "Sentinel-2, 10 m", "landsat": "Landsat, 30 m"}
for source, entry in summary["sources"].items():
    st.subheader(NAMES.get(source, source))
    if entry["status"] != "measured":
        st.write(f"{entry['status'].capitalize()}"
                 + (f": {entry['reason']}" if entry.get("reason") else "") + ".")
        continue
    scenes = entry.get("scene_dates")
    if scenes:
        gap = entry.get("gap_days")
        st.write(f"Satellite map built from {entry['scenes']} scenes, {scenes[0]} to {scenes[1]}"
                 + (f"; the drop was {gap[0]} to {gap[1]} days after them." if gap else "."))
    else:
        st.write(f"Scene dates: {entry.get('scene_dates_note') or 'not measured'}.")

    def share(value):
        return "not measured" if value is None else f"{value:.0%}"
    st.write(f"{entry['pixels']} satellite pixels covered by the photos. Agreement with the satellite "
             f"class: {share(entry['agreement_all'])} over all pixels, "
             f"{share(entry['agreement_without_other_and_shade'])} leaving out pixels whose CanSat "
             f"majority is shade or unclear ({entry['mappable_pixels']} pixels), because the "
             "satellite map has no such classes.")
    spread = entry.get("agreement_range_all")
    if spread:
        st.write(f"If the photo is shifted by {entry['misregistration_m']:.1f} m (the georeferencing "
                 f"error, at least half a satellite pixel) in eight directions, agreement ranges "
                 f"from {spread[0]:.0%} to {spread[1]:.0%}.")
        if entry.get("misregistration_wider_than_difference"):
            st.warning("The shift range is wider than the difference between the two agreement "
                       "figures above, so that difference is not reliable.")

    inside = data.get(f"comparison/inside_pixels_{source}.csv")
    if inside is not None:
        rows = []
        for r in inside.itertuples(index=False):
            record = r._asdict()
            bar = "".join(
                f"<span class='bar' style='display:inline-block;height:0.9rem;"
                f"width:{12 * (record[f'mean_fraction_{n}'] or 0):.2f}rem;"
                f"background:{contracts.CLASS_COLOURS[n]}' title='{contracts.CLASS_LABELS[n]}'></span>"
                for n in contracts.CLASS_IDS if record[f"mean_fraction_{n}"] == record[f"mean_fraction_{n}"])
            rows.append([ui.swatch(record["satellite_class"]), f"{record['pixels']:.0f}", bar]
                        + [("not measured" if record[f"mean_fraction_{n}"] != record[f"mean_fraction_{n}"]
                            else f"{record[f'mean_fraction_{n}']:.0%}") for n in contracts.CLASS_IDS])
        ui.table(["Satellite class", "Pixels", "Inside the pixel"]
                 + [contracts.CLASS_LABELS[n] for n in contracts.CLASS_IDS], rows)
        ui.class_key()
    purity = data.get(f"comparison/purity_summary_{source}.csv")
    if purity is not None:
        ui.table(["Satellite class", "Pixels", "Nearly pure (90% or more one class)",
                  "Mixed (under 50% one class)"],
                 [[ui.swatch(r.satellite_class), f"{r.pixels:.0f}",
                   "not measured" if pd.isna(r.share_pure) else f"{r.share_pure:.0%}",
                   "not measured" if pd.isna(r.share_mixed) else f"{r.share_mixed:.0%}"]
                  for r in purity.itertuples()])
    matrix = data.get(f"comparison/agreement_{source}.csv")
    if matrix is not None:
        with st.expander("Agreement matrix (rows: satellite class, columns: CanSat majority class)"):
            ui.table(["Satellite class", "Pixels"] + [contracts.CLASS_LABELS[n] for n in contracts.CLASS_IDS],
                     [[ui.swatch(r["satellite_class"]), f"{r['pixels']:.0f}"]
                      + ["not measured" if pd.isna(r[f"pct_{n}"]) else f"{r[f'pct_{n}']:.0f}%"
                         for n in contracts.CLASS_IDS] for _, r in matrix.iterrows()])

human = summary.get("human_only")
if human:
    st.subheader("Model trained on hand labels only")
    if human["status"] == "measured":
        st.write(f"From {human['images']} images labelled by hand: agreement "
                 f"{human['agreement_all']:.0%} over all pixels, "
                 f"{human['agreement_without_other_and_shade']:.0%} leaving out shade and unclear.")
    else:
        st.write(f"Not measured: {human['reason']}.")
for text in summary["notes"]:
    ui.note(ui.escape(text))
