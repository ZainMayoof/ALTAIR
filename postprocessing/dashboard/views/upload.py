from datetime import datetime, timezone

import streamlit as st

import data
import ui
from altair_post import intake
from altair_post.config import load_config

ui.head("Add a flight", "Team tools. Files from after the flight; live reception stays in Altair Mission Control.")

config = load_config(data.HERE.parent / "config.yaml")
suggestion = "DROP-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
run_id = st.text_input("Run name", value=suggestion, help="Letters, digits, - and _. An existing run is never overwritten.")
problem = intake.check_run_id(run_id, config)
if problem:
    st.error(problem)

extensions = ["zip", "csv", "log", "txt", "json", "yaml", "yml"] + [e.lstrip(".") for e in config["intake"]["image_extensions"]]
dropped = st.file_uploader("Drop everything here: the Mission Control ZIP, or CSV, SD log, flight log and photos",
                           accept_multiple_files=True, type=extensions)

uploads, unknown = [], []
for f in dropped or []:
    kind = intake.guess_kind(f.name, f.getvalue(), config)
    (uploads if kind else unknown).append((kind, f.name, f.getvalue()) if kind else f.name)
if unknown:
    st.warning("Not recognised, skipped: " + ", ".join(ui.escape(n) for n in unknown))

blocked = bool(problem) or not uploads
images = [u for u in uploads if u[0] == "image"]
for kind, name, blob in uploads:
    if kind == "image":
        continue
    result = intake.inspect_upload(kind, name, blob, config)
    if result["ok"]:
        st.write(f"{intake.KINDS[kind]}: {ui.escape(name)}, {result['summary']}")
    else:
        blocked = True
        st.error(f"{ui.escape(name)}: " + ui.escape("; ".join(result["problems"])))
if images:
    st.write(f"{len(images)} images")
    for _, name, blob in images[:200]:
        result = intake.inspect_upload("image", name, blob, config)
        if not result["ok"]:
            blocked = True
            st.error(f"{ui.escape(name)}: " + ui.escape("; ".join(result["problems"])))
    if len(images) > config["intake"]["max_images"]:
        blocked = True
        st.error(f"more than {config['intake']['max_images']} images")
if uploads and not any(k in ("mission_zip", "telemetry", "sd_log", "serial") for k, _, _ in uploads):
    blocked = True
    st.error("A run needs telemetry: the Mission Control ZIP or CSV, the SD log or the serial lines.")

if st.button("Save and analyse", disabled=blocked, type="primary"):
    try:
        intake.save_run(run_id, uploads, config)
    except ValueError as error:
        st.error(str(error))
    else:
        with st.spinner("Analysing. This takes a minute or two."):
            ok, log = intake.process_run(run_id, config)
        if ok:
            st.cache_data.clear()
            st.success(f"Saved {len(uploads)} files as run {run_id} and rebuilt the results.")
        else:
            st.error("The files were saved but the analysis failed. The last lines say why.")
        st.code("\n".join(log.strip().splitlines()[-15:]) or "no output")
st.caption("Processing a new run replaces the results on screen. Earlier runs stay in data/raw/runs.")
