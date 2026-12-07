from datetime import datetime, timezone

import streamlit as st

import data
import ui
from altair_post import intake
from altair_post.config import load_config

ui.shore()
st.title("Add flight data")
st.write("Drop the files from a drop here. This page works on files after the flight and does not "
         "read the radio: live reception stays in Altair Mission Control. The files are saved as a new "
         "run on this computer and the pipeline then analyses them. Nothing is sent anywhere else, "
         "and an existing run is never overwritten.")

config = load_config(data.HERE.parent / "config.yaml")
st.markdown("**Run name**")
suggestion = "DROP-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
run_id = st.text_input("Letters, digits, - and _", value=suggestion, label_visibility="collapsed")
problem = intake.check_run_id(run_id, config)
if problem:
    st.error(problem)

st.markdown("**Altair Mission Control export** (the ZIP from the Missions page: telemetry, session record, "
            "markers and thumbnails in one file)")
mission_zip = st.file_uploader(intake.KINDS["mission_zip"], type=["zip"], key="mission_zip")

st.markdown("**Or telemetry files** (give the one you have; the SD log is preferred when both are there)")
left, right = st.columns(2, gap="large")
with left:
    telemetry = st.file_uploader(intake.KINDS["telemetry"], type=["csv"], key="telemetry")
    serial = st.file_uploader(intake.KINDS["serial"], type=["txt", "log"], key="serial")
with right:
    sd_log = st.file_uploader(intake.KINDS["sd_log"], type=["csv"], key="sd_log")
    session = st.file_uploader(intake.KINDS["session"], type=["json"], key="session")

st.markdown("**Notes and images**")
flight_log = st.file_uploader(intake.KINDS["flight_log"], type=["yaml", "yml"], key="flight_log")
manifest = st.file_uploader(intake.KINDS["manifest"], type=["csv"], key="manifest")
images = st.file_uploader(intake.KINDS["image"] + "s", type=[e.lstrip(".") for e in
                          config["intake"]["image_extensions"]], accept_multiple_files=True, key="image")

uploads = [(kind, f.name, f.getvalue()) for kind, f in
           [("mission_zip", mission_zip), ("telemetry", telemetry), ("sd_log", sd_log), ("serial", serial), ("session", session),
            ("flight_log", flight_log), ("manifest", manifest)] if f is not None]
uploads += [("image", f.name, f.getvalue()) for f in images or []]

blocked = bool(problem) or not uploads
shown = [(kind, name, intake.inspect_upload(kind, name, blob, config)) for kind, name, blob in uploads
         if kind != "image"]
for kind, name, result in shown:
    if result["ok"]:
        st.write(f"{intake.KINDS[kind]}: {ui.escape(name)}, {result['summary']}")
    else:
        blocked = True
        st.error(f"{ui.escape(name)}: " + ui.escape("; ".join(result["problems"])))
if images:
    bad = [(f.name, intake.inspect_upload("image", f.name, f.getvalue(), config)) for f in images]
    bad = [(n, r) for n, r in bad if not r["ok"]]
    st.write(f"{len(images)} images")
    for name, result in bad[:5]:
        blocked = True
        st.error(f"{ui.escape(name)}: " + ui.escape("; ".join(result["problems"])))
    if len(images) > config["intake"]["max_images"]:
        blocked = True
        st.error(f"more than {config['intake']['max_images']} images")
if not any(k in ("mission_zip", "telemetry", "sd_log", "serial") for k, _, _ in uploads) and uploads:
    blocked = True
    st.error("A run needs telemetry: the Mission Control ZIP or CSV, the SD log or the serial lines.")

if st.button("Save and analyse", disabled=blocked, type="primary"):
    try:
        folder = intake.save_run(run_id, uploads, config)
    except ValueError as error:
        st.error(str(error))
    else:
        with st.spinner("Analysing. This takes a minute or two."):
            ok, log = intake.process_run(run_id, config)
        if ok:
            st.cache_data.clear()
            st.success(f"Saved {len(uploads)} files as run {run_id} and rebuilt the results. "
                       "Open The drop and Digital twin pages.")
        else:
            st.error("The files were saved but the analysis failed. The last lines say why.")
        st.code("\n".join(log.strip().splitlines()[-15:]) or "no output")
ui.note("Only the most recent run is shown on the other pages: processing a new run replaces the "
        "results on screen. The earlier run's files stay in data/raw/runs.")
