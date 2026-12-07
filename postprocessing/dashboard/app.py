"""ALTAIR results explorer: what the post-processing pipeline found, after the flight.

Run from this folder:  streamlit run app.py -- --data ../outputs/dashboard
It only reads and displays what the pipeline exported. Live telemetry stays in Altair Mission Control.
"""

from pathlib import Path

import streamlit as st

import data
import ui

HERE = Path(__file__).parent

st.set_page_config(page_title="ALTAIR results", page_icon=str(HERE / "assets" / "favicon.png"),
                   layout="wide", initial_sidebar_state="expanded")
st.logo(str(HERE / "assets" / "altair_header.svg"), size="large")
st.html(ui.CSS)

pages = [
    st.Page("views/summary.py", title="Overview", default=True),
    st.Page("views/reclamation.py", title="Reclamation"),
    st.Page("views/compare.py", title="CanSat vs satellite"),
    st.Page("views/drop.py", title="The drop"),
    st.Page("views/descent.py", title="Descent model"),
]
if st.session_state.get("team"):
    pages.append(st.Page("views/upload.py", title="Add data"))
page = st.navigation(pages, position="top")

try:
    found = data.manifest()
    if found is None and page.title == "Add data":
        page.run()          # the page that creates the first results has to open without any
    elif found is None:
        ui.head("No results yet", "Run the pipeline, or switch on Team tools below to add a flight.")
    else:
        if found["data_kind"] == "synthetic":
            st.html(ui.tag("SYNTHETIC DATA", "Nothing from the flight on these pages was measured.", "synth"))
        page.run()
        st.html(f"<p class='foot'>Team ALTAIR, CanSat Bahrain 2026. Sentinel-2 (Copernicus), Landsat (USGS), "
                f"ESA WorldCover. Built {found['built_at'][:10]}, code {found['git_commit']}.</p>")
except data.DataProblem as problem:
    st.error(str(problem))

st.toggle("Team tools", key="team", help="Adds the page for loading a new flight.")
