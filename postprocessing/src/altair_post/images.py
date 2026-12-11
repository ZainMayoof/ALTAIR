"""Drop images: capture time, height, screening and an index. No time is ever guessed."""

import re

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .outputs import Recorder

COLUMNS = ["run_id", "file", "time_utc", "time_source", "time_uncertainty_s", "height_m",
           "height_uncertainty_m", "sharpness", "clipped_fraction", "contrast", "low_contrast",
           "rh_context_pct", "gsd_cm", "georef_rmse_m", "kept", "reject_reason",
           "thumbnail_received"]


def list_images(folder, config):
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.suffix.lower() in config["images"]["extensions"]
                  and not p.name.startswith("."))


def require_images(run_id, config):
    """Stop a hand tool before it opens a window when the run has no camera photos."""
    folder = config["paths"]["runs"] / run_id / config["ingest"]["images_dir"]
    if not list_images(folder, config):
        raise FileNotFoundError(f"not measured: no images in run {run_id} (nothing to label or georeference)")


def from_sd_log(path, table, info, config):
    """Time of the first onboard-log row whose image counter reached this image."""
    found = re.search(config["images"]["number_pattern"], path.stem)
    if info["source"] != "sd_log" or not found:
        return None
    count = pd.to_numeric(table["image_count"], errors="coerce")
    rows = table[(count >= int(found.group(1))) & table["time_utc"].notna()]
    if rows.empty or not (count < int(found.group(1))).any():
        return None
    return rows["time_utc"].iloc[0], "onboard log", float(table["t_rel_s"].diff().median())


def from_filename(path, info, config):
    found = re.search(config["images"]["filename_time_pattern"], path.stem)
    if not found:
        return None
    when = pd.to_datetime(found.group(1), format="ISO8601", utc=True)
    uncertainty = info["flight_log"].get("image_time_uncertainty_s",
                                         config["images"]["filename_time_uncertainty_s"])
    return when, "file name", float(uncertainty)


def from_manifest(path, manifest):
    if manifest is None or path.name not in manifest.index:
        return None
    row = manifest.loc[path.name]
    if pd.isna(row.get("capture_time_utc")):
        return None
    return (pd.to_datetime(row["capture_time_utc"], utc=True),
            f"manifest ({row.get('time_source', 'unstated')})",
            float(row.get("time_uncertainty_s", np.nan)))


def read_camera_log(folder, config):
    """The SD camera's metadata.csv as {file name: boot_ms}, or None if there is none."""
    path = folder / config["images"]["camera_log_file"]
    if not path.exists():
        return None
    log = pd.read_csv(path)
    if not {"filename", "boot_ms"} <= set(log.columns):
        return None
    log = log.dropna(subset=["filename", "boot_ms"])
    return {str(name).split("/")[-1]: float(ms) for name, ms in zip(log["filename"], log["boot_ms"])}


def camera_ms(path, camera_log, config):
    """The camera's millisecond count for this photo: from metadata.csv, else from the name."""
    if camera_log and path.name in camera_log:
        return camera_log[path.name]
    found = re.search(config["images"]["camera_ms_pattern"], path.stem)
    return int(found.group(1)) if found else None


def from_sync(path, info, config, camera_log=None):
    """flight_log camera_sync: a photo of a UTC clock and the camera's millisecond count.

    The sync gives either camera_ms directly or file: the name of the clock photo, whose
    count is then read from the camera's metadata.csv. Only valid within one camera power-on.
    """
    sync = info["flight_log"].get("camera_sync")
    if not sync:
        return None
    ms = camera_ms(path, camera_log, config)
    reference = sync.get("camera_ms")
    if reference is None and sync.get("file") and camera_log:
        reference = camera_log.get(str(sync["file"]))
    if ms is None or reference is None:
        return None
    offset = (ms - float(reference)) / 1000.0
    source = "camera log + clock photo" if camera_log and path.name in camera_log else "clock sync photo"
    return (pd.to_datetime(sync["utc"], utc=True) + pd.to_timedelta(offset, "s"),
            source, float(sync.get("uncertainty_s", np.nan)))


def capture_time(path, table, info, manifest, config, camera_log=None):
    return (from_sd_log(path, table, info, config) or from_filename(path, info, config)
            or from_manifest(path, manifest) or from_sync(path, info, config, camera_log))


def height_at(when, table, uncertainty_s, flight, config):
    """Interpolated height and its uncertainty; (nan, nan) if not covered by telemetry."""
    data = table.dropna(subset=["time_utc", "height_m"])
    if len(data) < 2:
        return np.nan, np.nan
    seconds = (data["time_utc"] - when).dt.total_seconds().to_numpy()
    after = np.searchsorted(seconds, 0)
    if after == 0 and seconds[0] != 0 or after == len(seconds):
        return np.nan, np.nan
    before = max(after - 1, 0)
    gap = seconds[after] - seconds[before]
    if gap > config["images"]["interpolation_max_gap_s"]:
        return np.nan, np.nan
    heights = data["height_m"].to_numpy()
    height = float(np.interp(0, seconds, heights))
    rate = abs(heights[after] - heights[before]) / gap if gap else 0.0
    fitted = flight["descent_rate"]["value"]
    if fitted and flight["release_utc"] and (pd.to_datetime(flight["release_utc"]) <= when
                                             <= pd.to_datetime(flight["landing_utc"])):
        rate = fitted
    return height, float(rate * uncertainty_s) if np.isfinite(uncertainty_s) else np.nan


def rms_contrast(gray):
    """Standard deviation of a grey image scaled to 0 to 1. Low in haze or with a fogged lens."""
    return float(np.std(gray.astype(np.float64) / 255.0))


def humidity_near(when, table, config):
    """Telemetry humidity nearest the image time, for context only.

    The DHT11 lags by many seconds, so this is never used to reject or reclassify an image.
    NaN when the image has no time, humidity was not reported, or the nearest reading is too far.
    """
    if when is None or pd.isna(when) or "rh_pct" not in table:
        return np.nan
    data = table.dropna(subset=["time_utc", "rh_pct"])
    if data.empty:
        return np.nan
    gaps = (data["time_utc"] - when).abs().dt.total_seconds()
    nearest = gaps.idxmin()
    return float(data.loc[nearest, "rh_pct"]) if gaps[nearest] <= config["images"]["rh_context_max_gap_s"] else np.nan


def quality(path, config):
    """Sharpness (variance of the Laplacian), share of clipped pixels, shape, RMS contrast."""
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    width = config["images"]["analysis_width_px"]
    if image.shape[1] > width:  # compare all cameras at the same size
        image = cv2.resize(image, (width, round(image.shape[0] * width / image.shape[1])),
                           interpolation=cv2.INTER_AREA)
    return (float(cv2.Laplacian(image, cv2.CV_64F).var()),
            float(np.mean((image <= 2) | (image >= 253))), image.shape, rms_contrast(image))


def reject_reason(measured, config):
    if measured is None:
        return "unreadable file"
    reasons = []
    if measured[0] < config["images"]["min_sharpness"]:
        reasons.append("blurred")
    if measured[1] > config["images"]["max_clipped_fraction"]:
        reasons.append("badly exposed")
    return ", ".join(reasons)


def ground_sample_cm(height, width_px, config, pointing):
    fov = config["camera"]["hfov_deg"]
    if pointing != "down" or fov is None or not np.isfinite(height) or height <= 0:
        return np.nan
    return float(100 * 2 * height * np.tan(np.radians(fov) / 2) / width_px)


def build_index(table, info, flight, config):
    folder = config["paths"]["runs"] / info["run_id"]
    paths = list_images(folder / config["ingest"]["images_dir"], config)
    manifest_path = folder / config["images"]["manifest_file"]
    manifest = pd.read_csv(manifest_path).set_index("file") if manifest_path.exists() else None
    received = {p.stem for p in (folder / config["ingest"]["thumbnails_dir"]).glob("*")}
    have_thumbs = (folder / config["ingest"]["thumbnails_dir"]).is_dir()
    pointing = info["flight_log"].get("camera_pointing") or config["camera"]["pointing"]
    camera_log = read_camera_log(folder / config["ingest"]["images_dir"], config)
    rows = []
    for path in paths:
        timing = capture_time(path, table, info, manifest, config, camera_log)
        when, source, uncertainty = timing or (pd.NaT, "none", np.nan)
        height, height_uncertainty = (height_at(when, table, uncertainty, flight, config)
                                      if timing else (np.nan, np.nan))
        measured = quality(path, config)
        full = cv2.imread(str(path)) if measured else None
        reason = reject_reason(measured, config)
        rows.append({
            "run_id": info["run_id"], "file": path.name,
            "time_utc": when.isoformat(timespec="milliseconds") if timing else "",
            "time_source": source, "time_uncertainty_s": uncertainty, "height_m": height,
            "height_uncertainty_m": height_uncertainty,
            "sharpness": measured[0] if measured else np.nan,
            "clipped_fraction": measured[1] if measured else np.nan,
            "contrast": measured[3] if measured else np.nan,
            "low_contrast": bool(measured[3] < config["images"]["min_contrast"]) if measured else False,
            "rh_context_pct": humidity_near(when, table, config) if timing else np.nan,
            "gsd_cm": ground_sample_cm(height, full.shape[1], config, pointing)
            if full is not None else np.nan,
            "georef_rmse_m": np.nan, "kept": not reason, "reject_reason": reason,
            "thumbnail_received": (path.stem in received) if have_thumbs else None})
    inputs = [*info["inputs"], *paths, *([manifest_path] if manifest is not None else [])]
    if camera_log is not None:
        inputs.append(folder / config["ingest"]["images_dir"] / config["images"]["camera_log_file"])
    return pd.DataFrame(rows, columns=COLUMNS), paths, inputs


THUMBNAIL_COLUMNS = ["run_id", "file", "camera_boot", "image", "time_utc", "time_source",
                     "time_uncertainty_s", "height_m", "height_uncertainty_m", "reason"]


def thumbnail_time(boot, image, table):
    """(time, uncertainty s) of the first packet of this camera boot whose saved-image count
    reached this image number, or (None, reason). The image was saved between that packet and
    the one before it, so the uncertainty is one packet interval.
    """
    if not {"camera_boot", "image_count"} <= set(table.columns):
        return None, "not measured: telemetry has no camera counter"
    same = table[pd.to_numeric(table["camera_boot"], errors="coerce") == boot]
    same = same.dropna(subset=["time_utc"])
    if same.empty:
        return None, "not measured: camera boot in the file name not found in telemetry"
    count = pd.to_numeric(same["image_count"], errors="coerce")
    reached = same[count >= image]
    if reached.empty:
        return None, "not measured: telemetry never counted this image"
    first = reached.index[0]
    before = same.loc[:first].iloc[:-1]
    if before.empty or not (pd.to_numeric(before["image_count"], errors="coerce") < image).any():
        return None, "not measured: image already counted in the first packet of its boot"
    gap = (same.loc[first, "time_utc"] - before["time_utc"].iloc[-1]).total_seconds()
    return same.loc[first, "time_utc"], float(gap)


def thumbnail_index(table, info, flight, config):
    """Capture time and height of each radio thumbnail, from the telemetry camera counter."""
    folder = config["paths"]["runs"] / info["run_id"] / config["ingest"]["thumbnails_dir"]
    rows = []
    for path in list_images(folder, config):
        row = {"run_id": info["run_id"], "file": path.name, "camera_boot": None, "image": None,
               "time_utc": "", "time_source": "none", "time_uncertainty_s": np.nan,
               "height_m": np.nan, "height_uncertainty_m": np.nan, "reason": None}
        found = re.match(config["images"]["thumbnail_name_pattern"], path.stem)
        if not found:
            row["reason"] = "not measured: name is not <camera boot>_<image>"
            rows.append(row)
            continue
        row["camera_boot"], row["image"] = int(found.group(1)), int(found.group(2))
        when, extra = thumbnail_time(row["camera_boot"], row["image"], table)
        if when is None:
            row["reason"] = extra
        else:
            height, spread = height_at(when, table, extra, flight, config)
            row.update(time_utc=when.isoformat(timespec="milliseconds"),
                       time_source="camera_counter_step", time_uncertainty_s=extra,
                       height_m=height, height_uncertainty_m=spread,
                       reason=None if np.isfinite(height) else "not measured: no height at that time")
        rows.append(row)
    return pd.DataFrame(rows, columns=THUMBNAIL_COLUMNS)


def capture_rate(index, flight):
    """Images captured during the descent divided by its duration."""
    if not flight["detected"] or not flight["release_utc"]:
        return {"value": None, "reason": "no drop with known times"}
    if index.empty:
        return {"value": None, "reason": "no images"}
    times = pd.to_datetime(index["time_utc"].replace("", None), utc=True, format="ISO8601")
    if times.isna().all():
        return {"value": None, "reason": "images have no capture time"}
    start, end = (pd.to_datetime(flight[k], utc=True) for k in ("release_utc", "landing_utc"))
    inside = int(times.between(start, end).sum())
    untimed = int(times.isna().sum())
    return {"value": inside / (end - start).total_seconds(), "count": inside, "untimed": untimed,
            "reason": None}


def contact_sheet(index, paths, info, config):
    columns = config["images"]["contact_columns"]
    rows = -(-len(paths) // columns)
    fig, axes = plt.subplots(rows, columns, figsize=(2.6 * columns, 2.4 * rows + 0.6),
                             squeeze=False)
    for ax in axes.flat:
        ax.axis("off")
    for ax, path, row in zip(axes.flat, paths, index.itertuples()):
        image = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_4)
        if image is not None:
            ax.imshow(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        state = ("kept" if row.kept else f"rejected: {row.reject_reason}")
        if row.kept and row.low_contrast:
            state = "kept, LOW CONTRAST (not used for training labels)"
        height = f"{row.height_m:.0f} m" if np.isfinite(row.height_m) else "height not measured"
        ax.set_title(f"{row.file}\n{height} | {state}", fontsize=7,
                     color=("#b2182b" if not row.kept else "#b8860b" if row.low_contrast else "black"))
    fig.suptitle(f"Run {info['run_id']}: contact sheet", fontsize=11)
    fig.tight_layout()
    return fig


def run_images(table, info, flight, config):
    index, paths, inputs = build_index(table, info, flight, config)
    thumbnails = thumbnail_index(table, info, flight, config)
    rate = capture_rate(index, flight)
    recorder = Recorder(config, inputs, {"images": config["images"], "camera": config["camera"]})
    run = info["run_id"]
    if paths:
        recorder.figure(contact_sheet(index, paths, info, config),
                        "figures", run, "contact_sheet.png", dpi=90)
    return {"index": index, "paths": paths, "rate": rate, "recorder": recorder,
            "thumbnails": thumbnails}


def blur_threshold(sharp_folder, blurred_folder, config):
    """Suggest min_sharpness from test photos that are sharp and deliberately blurred."""
    values = {}
    for name, folder in [("sharp", sharp_folder), ("blurred", blurred_folder)]:
        found = [quality(p, config) for p in list_images(folder, config)]
        values[name] = [v[0] for v in found if v]
        if not values[name]:
            raise ValueError(f"no readable images in {folder}")
    low, high = max(values["blurred"]), min(values["sharp"])
    contrast = [v[3] for p in list_images(sharp_folder, config) if (v := quality(p, config))]
    return {"highest_blurred": low, "lowest_sharp": high, "lowest_sharp_contrast": min(contrast),
            "suggested": float(np.sqrt(max(low, 1e-6) * high)), "separated": low < high}
