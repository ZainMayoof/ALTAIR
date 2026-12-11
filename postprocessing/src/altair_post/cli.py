"""Command line: python -m altair_post <stage> --run <run_id>"""

import argparse
import sys
from pathlib import Path

from .config import load_config

RUN_STAGES = ["ingest", "qc", "flight", "environment", "link", "images", "surfaces",
              "scales", "thermal-link", "transect", "mosaic", "twin-descent", "twin-landing"]
SATELLITE_STAGES = ["satellite", "classify", "change", "index-check", "coast-check",
                    "thermal", "projection", "control-scan"]
FINISH_STAGES = ["scorecard", "export", "all"]
TOOLS = ["record", "label", "gcp", "lens", "blur-threshold", "settle-test", "explore", "add-run",
         "readiness", "pack", "site-elevation"]


def parser():
    p = argparse.ArgumentParser(prog="altair_post")
    p.add_argument("stage", choices=[*RUN_STAGES, *SATELLITE_STAGES, *FINISH_STAGES, *TOOLS])
    p.add_argument("--run", help="folder name under data/raw/runs")
    p.add_argument("--port", help="record: serial port of the receiver; explore: web port (default 8765)")
    p.add_argument("--baud", type=int, help="record: serial speed")
    p.add_argument("--file", help="image file name (label, gcp)")
    p.add_argument("--images", type=Path, help="folder of checkerboard photos (lens)")
    p.add_argument("--sharp", type=Path, help="folder of sharp test photos")
    p.add_argument("--blurred", type=Path, help="folder of blurred test photos")
    p.add_argument("files", nargs="*", type=Path,
                   help="add-run: the drop's files (Mission Control ZIP, CSV, SD log, flight log, photos)")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--prefill", action="store_true",
                   help="label: suggest classes from the satellite map (a person still confirms each)")
    p.add_argument("--refresh", action="store_true", help="satellite: search the catalogue again")
    return p


def list_runs(config):
    runs = config["paths"]["runs"]
    return sorted(p.name for p in runs.iterdir() if p.is_dir()) if runs.is_dir() else []


def show(files):
    for path in files:
        if "labelling" not in str(path) and "quicklooks" not in str(path.parent):
            print(f"  wrote {path}")


def add_run(run_id, paths, config):
    """Copy a drop's files into a new run folder (never overwriting one), then analyse it.

    Each file is recognised and checked first; nothing is saved if any file has a problem.
    """
    from . import intake
    uploads = []
    for path in paths:
        if path.is_dir():
            raise SystemExit(f"{path} is a folder: give the files inside it, for example {path}/*.jpg")
        data = path.read_bytes()
        kind = intake.guess_kind(path.name, data, config)
        if kind is None:
            print(f"  skipped {path.name}: not a file type a run uses")
            continue
        print(f"  {path.name}: {intake.KINDS[kind]}")
        uploads.append((kind, path.name, data))
    if not any(kind in ("mission_zip", "telemetry", "sd_log", "serial", "flight_log", "transect")
               for kind, _, _ in uploads):
        raise SystemExit("a run needs telemetry (the Mission Control ZIP or CSV, the SD log or the serial "
                         "lines), or at least flight_log.yaml or transect.csv when no telemetry came back")
    try:
        folder = intake.save_run(run_id, uploads, config)
    except ValueError as error:
        raise SystemExit(f"nothing saved: {error}")
    print(f"saved {len(uploads)} files to {folder}\nanalysing (a minute or two) ...")
    ok, log = intake.process_run(run_id, config)
    print(log.strip())
    if not ok:
        raise SystemExit("the files were saved but the analysis failed: the lines above say why")


def run_tool(args, config, p):
    if args.stage == "record":
        if not args.run:
            p.error("'record' needs --run")
        from .receive import record
        record(args.run, config, port=args.port, baud=args.baud)
    elif args.stage in ("label", "gcp"):
        if not (args.run and args.file):
            p.error(f"'{args.stage}' needs --run and --file")
        if args.stage == "label":
            from .surfaces import label_tool
            print(f"saved {label_tool(args.run, args.file, config, prefill=args.prefill)} labelled patches")
        else:
            from .georef import click_points
            print(f"saved {click_points(args.run, args.file, config)} control points")
    elif args.stage == "explore":
        from .explore import serve
        try:
            port = int(args.port) if args.port else 8765
        except ValueError:
            p.error("'explore --port' needs a number, for example 8765")
        serve(config, port)
    elif args.stage == "add-run":
        if not (args.run and args.files):
            p.error("'add-run' needs --run NAME and the drop's files, for example: "
                    "add-run --run DROP-1 export.zip photos/*.jpg")
        add_run(args.run, args.files, config)
    elif args.stage == "readiness":
        from .readiness import readiness
        text, ok = readiness(config, args.run)
        print(text)
        if not ok:
            raise SystemExit(1)
    elif args.stage == "pack":
        from .pack import pack
        print(f"wrote {pack(config)}\ncopy it to a USB stick; START_HERE.txt inside says how to open it offline")
    elif args.stage == "site-elevation":
        from .site_elevation import run_site_elevation
        run_site_elevation(config)
    elif args.stage == "settle-test":
        if not args.run:
            p.error("'settle-test' needs --run")
        from .environment import settle_test
        print(settle_test(args.run, config))
    elif args.stage == "lens":
        if not args.images:
            p.error("'lens' needs --images FOLDER")
        from .georef import lens_calibration
        result, path = lens_calibration(args.images, config)
        print(f"{len(result['photos'])} photos, error {result['rms_error_px']:.2f} px, "
              f"horizontal field of view {result['hfov_deg']:.1f} deg\n  wrote {path}\n"
              "put the field of view into config.yaml (camera.hfov_deg)")
    else:
        if not (args.sharp and args.blurred):
            p.error("'blur-threshold' needs --sharp and --blurred")
        from .images import blur_threshold
        found = blur_threshold(args.sharp, args.blurred, config)
        print(found)
        if not found["separated"]:
            print("sharp and blurred photos overlap: no clean threshold")


def run_satellite_stage(stage, config, refresh):
    if stage == "satellite":
        from .satellite import run_satellite
        show(run_satellite(config, refresh=refresh))
    elif stage == "index-check":
        from .satellite.index_check import run_index_check
        show(run_index_check(config))
    elif stage == "coast-check":
        from .satellite.coast import run_coast_check
        show(run_coast_check(config))
    elif stage == "thermal":
        from .satellite.thermal import run_thermal
        show(run_thermal(config, refresh=refresh))
    elif stage == "projection":
        from .satellite.projection import run_projection
        show(run_projection(config))
    elif stage == "control-scan":
        from .satellite.control_scan import run_control_scan
        show(run_control_scan(config))
    elif stage == "classify":
        from .satellite.analysis import run_classify
        show(run_classify(config)[3].written)
    else:
        from .satellite.analysis import run_analysis
        show(run_analysis(config, refresh=refresh))


def twin_without_run(config, landing=True):
    from .twin import landing as landing_twin
    from .twin.descent import run_descent_twin
    result, files = run_descent_twin(config)
    show(files)
    if result.get("needs"):
        print("fill in for real predictions: " + ", ".join(result["needs"]))
    if landing and result.get("enabled"):
        found, more = landing_twin.run_landing_twin(config, result)
        landing_twin.attach(result, found)
        show(more)
        if found.get("reason"):
            print(f"landing twin: {found['reason']}")
    return result


def finish(args, config):
    """Per-run stages, scorecard and export. With no --run, every run."""
    from .export import run_export
    from .pipeline import run_pipeline
    from .scorecard import run_scorecard

    if args.stage == "all" and not args.run:  # full rebuild from data/raw
        run_satellite_stage("satellite", config, args.refresh)
        run_satellite_stage("change", config, args.refresh)
        run_satellite_stage("thermal", config, args.refresh)
        run_satellite_stage("projection", config, args.refresh)
    runs = [args.run] if args.run else list_runs(config)
    results, card = {}, None
    for run_id in runs:
        results, files = run_pipeline(run_id, config)
        card, more = run_scorecard(results, config)
        print(f"{run_id}: {len(results['table'])} rows from {results['info']['source']}")
        show(files + more)
    twin = twin_without_run(config) if not runs else None
    if card is None:
        card, _ = run_scorecard(results, config)
    if args.stage in ("export", "all"):
        print(f"  wrote {run_export(results, card, config, twin)}"
              + (f" (run {results['run_id']})" if results else " (satellite only)"))
    print(card[["id", "status", "measured"]].to_string(index=False))


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.stage in TOOLS:
            run_tool(args, config, p)
        elif args.stage in SATELLITE_STAGES:
            run_satellite_stage(args.stage, config, args.refresh)
        elif args.stage in FINISH_STAGES:
            finish(args, config)
        else:
            if not args.run and args.stage in ("twin-descent", "twin-landing"):
                twin_without_run(config, landing=args.stage == "twin-landing")  # a prediction table needs no flight
                return 0
            if not args.run:
                p.error(f"stage '{args.stage}' needs --run <run_id>")
            from .pipeline import run_pipeline
            results, files = run_pipeline(args.run, config, until=args.stage)
            print(f"{args.run}: {len(results['table'])} rows from {results['info']['source']}")
            show(files)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
