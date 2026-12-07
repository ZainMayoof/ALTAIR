import pandas as pd
import streamlit as st

import data
import ui
from data import contracts

matrix = data.get("change_matrix.csv")
after = data.map_entry("study", "after", "classes")
provisional = bool(after and "provisional" in after[0]["epoch_label"])

ui.head("Reclamation in Bahrain Bay", "",
        ui.tag("epochs provisional", "The before and after periods have not been approved yet.", "warn")
        if provisional else "")

moved = None
if matrix is not None:
    moved = matrix[(matrix["aoi"] == "study") & (matrix["from_class"] == "water")
                   & (matrix["to_class"].isin(["built_up", "bare_reclaimed"]))]
series = data.get("area_timeseries.csv")
if series is None or not (series["aoi"] == "study").any():
    st.write("Not produced yet.")
else:
    frame = series[(series["aoi"] == "study") & series["class"].isin(["water", "built_up", "bare_reclaimed", "vegetation"])]
    names = [n for n in ["water", "built_up", "bare_reclaimed", "vegetation"] if n in set(frame["class"])]
    ui.show_chart(ui.area_lines(frame, names))
if moved is not None and len(moved):
    first = moved.iloc[0]
    total = moved["area_ha"].sum()
    split = {r.to_class: r.area_ha for r in moved.itertuples()}
    st.html(f"<p class='sentence'><b>{total:,.0f} hectares</b> of water became land between "
            f"{first.from_epoch} and {first.to_epoch}: {split.get('built_up', 0):,.0f} built-up, "
            f"{split.get('bare_reclaimed', 0):,.0f} bare or reclaimed"
            + ui.tag("scene range only", "The 95% ranges cover which satellite scenes were used. Classification "
                     "error has not been measured against hand-labelled points.", "warn") + "</p>")

score = data.get("scorecard.csv")
st.html("<h2>Mission success criteria</h2>")
if score is None:
    st.write("Not produced yet.")
else:
    def detail(r):
        if r.status == "not measured":
            return "" if pd.isna(r.reason) else str(r.reason)
        return "" if pd.isna(r.measured) else str(r.measured).split(";")[0]
    ui.chips([(r.status, f"{r.id} {r.criterion}", detail(r)) for r in score.itertuples()])
