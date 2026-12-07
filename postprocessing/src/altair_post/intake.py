"""Take flight files dropped into the dashboard and turn them into a run folder.

Nothing is analysed here and nothing is ever overwritten: every upload becomes a new run
folder under data/raw/runs/<run_id>/, written once. The pipeline then reads that folder
exactly as it reads one filled by hand or by the live recorder. Files are checked first so
the person sees what is wrong with a file before anything is saved.
"""

import contextlib
import io
import json
import re
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pandas as pd
import yaml

from . import ingest

# (what the file is, the name it is saved under or None to keep the uploaded name)
KINDS = {
    "telemetry": "Mission Control telemetry export (CSV)",
    "sd_log": "Onboard SD log (CSV)",
    "serial": "Raw serial or LoRa lines (text)",
    "session": "Mission Control session file (JSON)",
    "flight_log": "Flight log written by the team (YAML)",
    "manifest": "Image capture times (CSV, optional)",
    "image": "Image from the CanSat camera",
}


def check_run_id(run_id, config):
    """None if the id can be used, else the reason it cannot."""
    if not run_id or not re.match(config["intake"]["run_id_pattern"], run_id):
        return "use letters, digits, - and _ only, starting with a letter or digit (up to 64)"
    if (config["paths"]["runs"] / run_id).exists():
        return f"a run called {run_id} already exists and is never overwritten: pick another name"
    return None


def safe_name(name):
    """The file name only: no folders, so an upload cannot write outside its run folder."""
    return Path(str(name).replace("\\", "/")).name


def inspect_upload(kind, name, data, config):
    """{ok, summary, problems} for one file. Never raises for a bad file."""
    limit = config["intake"]["max_file_mb"] * 1024 * 1024
    if kind not in KINDS:
        return {"ok": False, "summary": "", "problems": [f"unknown kind {kind}"]}
    if len(data) == 0:
        return {"ok": False, "summary": "", "problems": ["the file is empty"]}
    if len(data) > limit:
        return {"ok": False, "summary": "",
                "problems": [f"larger than {config['intake']['max_file_mb']} MB"]}
    try:
        return {"ok": True, "summary": _inspect(kind, name, data, config), "problems": []}
    except Exception as error:     # a bad file is reported, not allowed to stop the page
        return {"ok": False, "summary": "", "problems": [str(error)]}


def _inspect(kind, name, data, config):
    if kind == "image":
        if Path(name).suffix.lower() not in config["intake"]["image_extensions"]:
            raise ValueError("not a .jpg, .jpeg or .png file")
        if cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) is None:
            raise ValueError("cannot be read as an image")
        return "image"
    if kind == "flight_log":
        found = yaml.safe_load(data.decode("utf-8"))
        if found is not None and not isinstance(found, dict):
            raise ValueError("a flight log is a list of name: value lines")
        return f"{len(found or {})} entries"
    if kind == "session":
        found = json.loads(data.decode("utf-8"))
        if not isinstance(found, dict) or "session" not in found:
            raise ValueError("no 'session' entry: is this a Mission Control session file?")
        return "session file (only the packet and image counts are read)"
    if kind == "serial":
        text = data.decode("utf-8", errors="replace").splitlines()
        fields, limits = config["ingest"]["serial_fields"], config["ingest"]["serial_pressure_hpa"]
        good = sum(ingest.parse_line(line, fields, limits) is not None for line in text if line.strip())
        if not good:
            raise ValueError("no line could be read as a telemetry packet in the firmware order "
                             f"({', '.join(fields)})")
        return f"{good} packets readable out of {len([t for t in text if t.strip()])} lines"
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / safe_name(name)
        path.write_bytes(data)
        if kind == "manifest":
            frame = pd.read_csv(path)
            if "file" not in frame.columns:
                raise ValueError("the manifest needs a 'file' column")
            return f"{len(frame)} images listed"
        if kind == "telemetry":
            table = ingest.read_mission_control(path)
        else:
            table = ingest.read_sd_log(path, {})
    rows = len(table)
    when = table["time_utc"].dropna()
    span = f", {when.min():%Y-%m-%d %H:%M:%S} to {when.max():%H:%M:%S} UTC" if len(when) else ", no clock time"
    return f"{rows:,} rows{span}"


def target_name(kind, name, config):
    """The name a file is saved under inside the run folder, and its sub folder."""
    names = config["ingest"]
    if kind == "telemetry":
        return Path(names["mission_control_files"][0])
    if kind == "sd_log":
        return Path(names["sd_log_files"][0])
    if kind == "serial":
        return Path(names["serial_files"][0])
    if kind == "session":
        return Path(names["session_file"])
    if kind == "flight_log":
        return Path(names["flight_log_file"])
    if kind == "manifest":
        return Path(config["images"]["manifest_file"])
    return Path(names["images_dir"]) / safe_name(name)


def save_run(run_id, uploads, config):
    """Write the files of a new run. uploads: list of (kind, name, bytes). Returns the folder.

    Refuses an id that exists, a second file for a one-file kind, too many images, and any
    file that failed its check. A run that fails part way is removed again.
    """
    problem = check_run_id(run_id, config)
    if problem:
        raise ValueError(problem)
    if not uploads:
        raise ValueError("no files to save")
    images = [u for u in uploads if u[0] == "image"]
    if len(images) > config["intake"]["max_images"]:
        raise ValueError(f"{len(images)} images is more than the limit of {config['intake']['max_images']}")
    singles = [u[0] for u in uploads if u[0] != "image"]
    if len(singles) != len(set(singles)):
        raise ValueError("only one file of each kind can go in a run")
    for kind, name, data in uploads:
        checked = inspect_upload(kind, name, data, config)
        if not checked["ok"]:
            raise ValueError(f"{safe_name(name)}: " + "; ".join(checked["problems"]))
    folder = config["paths"]["runs"] / run_id
    folder.mkdir(parents=True, exist_ok=False)
    try:
        seen = set()
        for kind, name, data in uploads:
            target = folder / target_name(kind, name, config)
            if target in seen:
                raise ValueError(f"two images are both called {target.name}")
            seen.add(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def process_run(run_id, config):
    """Run every stage and rebuild outputs/dashboard for one run. Returns (ok, log text).

    Same code path as: python -m altair_post all --run <run_id>
    """
    from . import cli

    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            cli.finish(SimpleNamespace(stage="all", run=run_id, refresh=False), config)
    except Exception as error:
        return False, out.getvalue() + f"\nerror: {error}"
    return True, out.getvalue()
