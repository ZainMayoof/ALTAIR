"""python -m altair_post readiness [--run <run_id>]: is everything in place for drop day?

Prints a short checklist. A BLOCK line means the drop-day quick look cannot be shown; the
command then exits with a non-zero code. A WARN line means a result will be "not measured" or
rest on a design value until someone fills it in. Nothing is changed or written.
"""

from .export import validate

LEVELS = {
    "A": "telemetry and camera photos: everything can be shown",
    "B": "telemetry and radio thumbnails: flight, environment, thumbnails with heights, satellite",
    "C": "telemetry with humidity, no images: flight, ground readings, references, satellite",
    "D": "telemetry with humidity empty (DHT11 nan): as C, humidity not measured",
    "E": "no usable telemetry: satellite results, ground transect, scorecard",
}
LOG_FIELDS = ["release_height_m", "release_height_method", "release_time_utc", "landing_time_utc",
              "camera_pointing", "camera_sync", "references"]


def satellite_checks(config):
    tables, maps = config["paths"]["tables"] / "satellite", config["paths"]["maps"]
    needed = [tables / "change_summary.json", tables / "thermal_class_summary.csv",
              *[maps / name for name in config["thermal_link"]["seasons"].values()]]
    missing = [p.name for p in needed if not p.exists()]
    if missing:
        return [("BLOCK", "satellite outputs", f"missing {', '.join(missing)}: run "
                 "python -m altair_post all (needs internet the first time, takes long)")]
    return [("OK", "satellite outputs", "present")]


def dashboard_checks(config):
    folder = config["paths"]["dashboard"]
    if not (folder / "manifest.json").exists():
        return [("BLOCK", "outputs/dashboard", "no manifest.json: run python -m altair_post all --run <id>")]
    try:
        validate(folder)
    except (ValueError, KeyError, OSError) as error:
        return [("BLOCK", "outputs/dashboard", f"manifest.json does not pass the contract: {error}")]
    return [("OK", "outputs/dashboard", "manifest.json valid")]


def config_checks(config):
    out = []
    tower = config.get("tower") or {}
    if not config["thermal_link"]["tower_confirmed"]:
        out.append(("WARN", "tower position", "not confirmed (thermal_link.tower_confirmed: false). "
                    "With no images and no GPS it is the only way thermal-link can place the drop "
                    "on the Landsat map. Take a phone GPS reading at the release point, put it in "
                    "tower.lat/lon and set tower_confirmed: true"))
    elif tower.get("lat") is None:
        out.append(("WARN", "tower position", "confirmed but tower.lat/lon is empty"))
    else:
        out.append(("OK", "tower position", f"confirmed at {tower['lat']}, {tower['lon']}"))
    if config.get("release_height_m") is None:
        out.append(("WARN", "release_height_m", "not set: the height measured from pressure cannot "
                    "be checked against a known height, and the landing model uses example heights. "
                    "Measure on the day (the 201 m roof height is not the release height)"))
    if config["twin"]["landing"].get("event_date") is None:
        out.append(("WARN", "twin.landing.event_date", "not set: the landing model cannot pick drop-day hours"))
    if config["environment"]["accuracy"].get("bmp180_temp_c") is None:
        out.append(("WARN", "environment.accuracy.bmp180_temp_c", "not set: comparisons with the "
                    "handheld reference give no verdict. Take it from the Bosch BMP180 datasheet"))
    if config["camera"].get("hfov_deg") is None:
        out.append(("WARN", "camera.hfov_deg", "not set: ground pixel size and photo footprints are "
                    "not measured. Run the lens calibration or take it from the camera datasheet"))
    descent = config["twin"]["descent"]
    out.append(("WARN", "twin.descent mass and canopy",
                f"mass {descent.get('mass_kg')} kg and canopy {descent.get('canopy_diameter_m')} m are "
                "CDR design values, not measured: weigh the CanSat with its parachute and measure the canopy"))
    if config["ingest"].get("expected_radio_id") is None:
        out.append(("WARN", "ingest.expected_radio_id", "not set: the CanSat id in packets is not checked"))
    return out


def run_level(run_id, config):
    """(level letter, lines) for one run folder, from the files it holds."""
    from . import ingest
    folder = config["paths"]["runs"] / run_id
    if not folder.is_dir():
        return None, [("BLOCK", f"run {run_id}", f"no folder {folder}")]
    names = config["ingest"]
    has = lambda candidates: any((folder / n).exists() for n in candidates)  # noqa: E731
    telemetry = has(names["sd_log_files"] + names["mission_control_files"] + names["serial_files"])
    from .images import list_images
    photos = len(list_images(folder / names["images_dir"], config))
    thumbs = ingest.count_files(folder / names["thumbnails_dir"]) or 0
    lines = [("INFO", "files", f"telemetry {'yes' if telemetry else 'no'}; camera photos {photos}; "
              f"radio thumbnails {thumbs}; flight_log.yaml "
              f"{'yes' if (folder / names['flight_log_file']).exists() else 'no'}; transect.csv "
              f"{'yes' if (folder / config['transect']['file']).exists() else 'no'}")]
    if not telemetry:
        level = "E"
    elif photos:
        level = "A"
    elif thumbs:
        level = "B"
    else:
        table, _ = ingest.load_run(run_id, config)
        level = "D" if table["rh_pct"].isna().all() else "C"
    lines.append(("INFO", "fallback level", f"{level}: {LEVELS[level]}"))
    log_path = folder / names["flight_log_file"]
    if log_path.exists():
        import yaml
        log = yaml.safe_load(log_path.read_text(encoding="utf-8")) or {}
        empty = [k for k in LOG_FIELDS if not log.get(k)]
        refs = log.get("references") or []
        empty += [f"references[{i}].{k}" for i, r in enumerate(refs) for k, v in (r or {}).items() if v is None]
        if empty:
            lines.append(("WARN", "flight_log.yaml", f"still empty: {', '.join(empty)}"))
    else:
        lines.append(("WARN", "flight_log.yaml", "missing: copy templates/flight_log.example.yaml"))
    if level == "A" and not (log_path.exists() and (yaml_value(log_path, "camera_sync"))):
        lines.append(("WARN", "camera photo times", "no camera_sync in flight_log.yaml: photos from the "
                      "SD camera have no UTC time, so no height"))
    return level, lines


def yaml_value(path, key):
    import yaml
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get(key)


def readiness(config, run_id=None):
    """(text, ok). ok is False when a blocking item fails."""
    lines = [*satellite_checks(config), *dashboard_checks(config), *config_checks(config)]
    if run_id:
        _, found = run_level(run_id, config)
        lines += found
    width = max(len(name) for _, name, _ in lines)
    text = "\n".join(f"{state:5} {name:<{width}}  {detail}" for state, name, detail in lines)
    ok = not any(state == "BLOCK" for state, _, _ in lines)
    text += "\n\n" + ("Ready: nothing blocking." if ok else "NOT READY: fix the BLOCK lines first.")
    return text, ok
