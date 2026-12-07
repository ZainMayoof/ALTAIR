import re

import pandas as pd
import streamlit as st

import data
import ui
from data import contracts

matrix = data.get("change_matrix.csv")
before = data.map_entry("study", "before", "true_colour")
after = data.map_entry("study", "after", "true_colour")
provisional = bool(after and "provisional" in after[0]["epoch_label"])

ui.head("Reclamation in Bahrain Bay", "Satellite records back then and now, and what a CanSat photo adds.",
        ui.tag("epochs provisional", "The before and after periods have not been approved yet.", "warn")
        if provisional else "")

moved = None
if matrix is not None:
    moved = matrix[(matrix["aoi"] == "study") & (matrix["from_class"] == "water")
                   & (matrix["to_class"].isin(["built_up", "bare_reclaimed"]))]
if before is None or after is None:
    st.write("Not produced yet.")
else:
    from PIL import Image
    wide = lambda e: ui.smooth(Image.fromarray(e[1][:, :, :3]), 1400)
    ui.swipe(wide(before), wide(after), before[0]["epoch_label"].split(" ")[0],
             after[0]["epoch_label"].split(" ")[0], height=430, fit="cover",
             key=(before[0]["file"], after[0]["file"]))
if moved is not None and len(moved):
    first = moved.iloc[0]
    total = moved["area_ha"].sum()
    st.html(f"<p class='sentence'><b>{total:,.0f} hectares</b> of water became land between "
            f"{first.from_epoch} and {first.to_epoch}"
            + ui.tag("scene range only", "The 95% ranges cover which satellite scenes were used. Classification "
                     "error has not been measured against hand-labelled points.", "warn") + "</p>")
    items = []
    for target, words in [("built_up", "became built-up"), ("bare_reclaimed", "became bare or reclaimed")]:
        row = moved[moved["to_class"] == target]
        if len(row):
            r = row.iloc[0]
            items.append((f"{r.area_ha:,.0f}", "ha", f"{words}, range {r.ci_low:,.0f} to {r.ci_high:,.0f}"))
    ui.strip(items)
    ui.go("views/reclamation.py", "Explore the change")

flight = data.get("flight.json")
score = data.get("scorecard.csv")
st.html("<h2>The drop</h2>")
if flight is None or not flight["flight_detected"]:
    st.write("No drop detected in this run.")
else:
    rate, height, delivery = flight["descent_rate_ms"], flight["release_height_m"], flight["packet_delivery"]
    images_s = None
    if score is not None:
        s1 = score[score["id"] == "S1"]["measured"]
        found = re.search(r"[\d.]+", str(s1.iloc[0])) if len(s1) else None
        images_s = float(found.group()) if found else None
    ui.strip([
        (f"{rate['value']:.1f}", "m/s", "descent rate" + ui.tag(f"± {rate['uncertainty']:.2f}",
            f"Straight-line fit of height against time, from {rate['n']} readings. The requirement is 5 to 11 m/s.", "good")),
        (f"{height['value']:.0f}", "m", "release height"),
        ("not measured" if images_s is None else f"{images_s:.1f}", "" if images_s is None else "per s", "images"),
        ("not measured" if delivery["value"] is None else f"{delivery['value']:.0%}", "", "packets received"),
    ])
    ui.band(rate["value"], 5, 11, 0, 14, f"Descent rate {rate['value']:.1f} m/s against the 5 to 11 m/s requirement")
    st.caption("Descent rate against the 5 to 11 m/s requirement (shaded).")
    ui.go("views/drop.py", "Scrub through the descent")

st.html("<h2>Success criteria</h2>")
if score is None:
    st.write("Not produced yet.")
else:
    def detail(r):
        if r.status == "not measured":
            return "" if pd.isna(r.reason) else str(r.reason)
        return "" if pd.isna(r.measured) else str(r.measured).split(";")[0]
    ui.chips([(r.status, f"{r.id} {r.criterion}", detail(r)) for r in score.itertuples()])
    ui.help_popover("A criterion is **met** or **not met** only when it was measured. **Not measured** "
                    "means the data to test it does not exist, which is not a failure. S7 compares two "
                    "satellite epochs; its accuracy has not yet been measured against hand-labelled points.")
