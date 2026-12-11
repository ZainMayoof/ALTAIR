"""Write a small, obviously SYNTHETIC dashboard export for tests.

    python tests/make_dashboard_fixture.py <folder>
"""

import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from altair_post import contracts as C  # noqa: E402
from altair_post.export import Builder, validate, write_png  # noqa: E402
from synthetic import synthetic_drop  # noqa: E402


def classes(split, size=60):
    image = np.full((size, size), C.CLASS_IDS["water"], np.uint8)
    image[:, :split] = C.CLASS_IDS["built_up"]
    image[:10, :split] = C.CLASS_IDS["bare_reclaimed"]
    image[-10:, :split] = C.CLASS_IDS["vegetation"]
    return image


def twin_export(folder, kind):
    """Descent twin files from the real code on SYNTHETIC data: kind 'fit' or 'short'."""
    import tempfile
    from altair_post.config import load_config
    from altair_post.pipeline import run_pipeline
    from synthetic import synthetic_dynamic_drop, write_synthetic_power
    root = Path(tempfile.mkdtemp())
    config = load_config(Path(__file__).resolve().parents[1] / "config.yaml")
    config["paths"] = {name: root / name for name in config["paths"]}
    config["paths"]["runs"].mkdir()
    write_synthetic_power(config["paths"]["power"], speed_ms=5.0, from_deg=250.0)
    options = ({"release_height_m": 150.0, "terminal_speed_ms": 6.5} if kind == "fit"
               else {"release_height_m": 20.0, "terminal_speed_ms": 12.0, "interval_s": 2.0})
    table, _ = synthetic_dynamic_drop(**options)
    run = config["paths"]["runs"] / "SYNTHETIC"
    run.mkdir()
    table.to_csv(run / "telemetry.csv", index=False)
    results, _ = run_pipeline("SYNTHETIC", config)
    return results["twin_descent"]


def explorer_files(out, size=60):
    """SYNTHETIC map explorer files (src/altair_post/contracts.py) on a small 60 x 60 grid."""
    from altair_post.explorer_data import (b64, categorical_png, centi, class_legend,
                                           transitions_map)
    from altair_post.satellite.classify import COLOURS

    before, after = classes(40, size), classes(50, size)
    bounds = [50.556, 26.224, 50.607, 26.270]
    out.json("explorer/grid.json", {
        "crs": "EPSG:32639", "resolution_m": 30, "width": size, "height": size,
        "bounds_utm": [455685, 2900565, 457485, 2902365], "bounds_lonlat": bounds,
        "epochs": {"before": [1997, 2001], "after": [2022, 2026]}, "control_aoi": "SYNTHETIC",
        "aoi_name": "SYNTHETIC"})
    layers = []
    for key, image in [("before", before), ("after", after)]:
        name = f"explorer/layers/classes_{key}.png"
        categorical_png(out.path(name), image, COLOURS)
        layers.append({"id": f"classes_{key}", "mode": "then_now", "group": "classes",
                       "title": f"SYNTHETIC classes {key}", "year": None, "epoch": key,
                       "season": None, "png": name, "bounds_lonlat": bounds,
                       "legend": class_legend(), "source": "SYNTHETIC", "caveat": None,
                       "reliable": True})
    out.json("explorer/layers.json", layers)
    lst = np.where(after == C.CLASS_IDS["water"], 31.0, 45.0)
    out.json("explorer/pixels.json", {
        "shape": [size, size], "years": [2001, 2026], "scenes_per_year": [5, 5],
        "classes_u8": b64(np.stack([before, after]).astype(np.uint8)),
        "lst_cK_i16": {f"{s}_{k}": b64(centi(lst)) for s in ("aug_oct", "december")
                       for k in ("before", "after")},
        "transition_u8": b64(transitions_map(before, after)),
        "reclaimed_u8": b64(((before == 1) & (after != 1)).astype(np.uint8))})
    out.json("explorer/whatif.json", {
        "status": "not run: SYNTHETIC fixture", "model": {"kind": "forest", "cv_r2": None,
                                                         "cv_rmse_k": None, "gate": 0.5,
                                                         "note": None},
        "targets": [], "delta_cK_i16": {}, "rmse_k": None, "caveats": ["SYNTHETIC"]})
    out.json("explorer/findings.json", [
        {"id": i, "title": f"SYNTHETIC {i}", "value": None, "unit": None, "low": None,
         "high": None, "status": "not measured", "evidence": None, "caveat": "SYNTHETIC fixture"}
        for i in C.FINDING_IDS])


def make_fixture(folder, twin="fit"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = Builder(folder)

    for aoi in ("study", "control"):
        for epoch, split in [("before", 20), ("after", 40)]:
            for kind in ("classes", "true_colour"):
                name = f"maps/{aoi}_{epoch}_{kind}.png"
                image = classes(split)
                write_png(out.path(name), image if kind == "classes"
                          else np.dstack([image * 40] * 3))
                out.maps.append({"id": f"{aoi}_{epoch}_{kind}", "file": name, "kind": kind,
                                 "aoi": aoi, "epoch": epoch, "epoch_label": f"synthetic {epoch}",
                                 "sensor": "Synthetic", "scene_dates": ["2000-01-01"],
                                 "pixel_size_m": 30, "crs": "EPSG:32639",
                                 "bounds_latlon": [[26.0, 50.0], [26.1, 50.1]]})
    # a SYNTHETIC stand-in for the 10 m photo on the first page
    write_png(out.path("maps/study_current_true_colour.png"),
              np.dstack([classes(30) * 40] * 3))
    out.maps.append({"id": "study_current_true_colour", "file": "maps/study_current_true_colour.png",
                     "kind": "true_colour", "aoi": "study_10m", "epoch": "current",
                     "epoch_label": "synthetic", "sensor": "Synthetic", "scene_dates": ["2000-01-01"],
                     "pixel_size_m": 10, "crs": "EPSG:32639",
                     "bounds_latlon": [[26.0, 50.0], [26.1, 50.1]]})
    write_png(out.path("maps/study_sometimes_water.png"), (classes(60) > 2).astype(np.uint8))
    out.maps.append({"id": "study_either_sometimes_water", "file": "maps/study_sometimes_water.png",
                     "kind": "sometimes_water", "aoi": "study", "epoch": "either",
                     "epoch_label": "synthetic", "sensor": "Landsat", "scene_dates": [],
                     "pixel_size_m": 30, "crs": "EPSG:32639", "bounds_latlon": out.maps[0]["bounds_latlon"]})
    out.json("maps/index.json", out.maps)
    out.csv("area_timeseries.csv", pd.DataFrame(
        [{"aoi": a, "year": y, "sensor": "Synthetic", "months": "8 9 10", "class": n,
          "area_ha": 100 + 10 * i + y - 2000, "fraction": 0.25, "ci_low": 95 + 10 * i + y - 2000,
          "ci_high": 105 + 10 * i + y - 2000, "n_scenes": 3}
         for a in ("study", "control") for y in (2000, 2001, 2002)
         for i, n in enumerate(list(C.CLASS_IDS)[:4])]))
    out.csv("change_matrix.csv", pd.DataFrame(
        [{"aoi": a, "from_epoch": "synthetic before", "to_epoch": "synthetic after",
          "from_class": "water", "to_class": n, "area_ha": 10, "ci_low": 8, "ci_high": 12}
         for a in ("study", "control") for n in ("built_up", "bare_reclaimed")]))
    out.csv("accuracy.csv", pd.DataFrame(
        [{"epoch": "2000", "method": "synthetic", "class": "water", "precision": 0.5,
          "recall": 0.5, "f1": 0.5, "support": 10, "overall_accuracy": 0.5, "kappa": 0.1,
          "reference": "worldcover"}]))
    out.csv("scorecard.csv", pd.DataFrame(
        [{"id": "S1", "criterion": "Synthetic criterion", "target": "synthetic",
          "measured": "", "status": "not measured", "evidence": "", "reason": "synthetic"}]))

    table, truth = synthetic_drop()
    start = pd.to_datetime(table["time"], utc=True)
    telemetry = pd.DataFrame({c: np.nan for c in C.TELEMETRY_COLUMNS}, index=table.index)
    telemetry["run_id"] = "SYNTHETIC"
    telemetry["time_utc"] = table["time"]
    telemetry["time_local"] = start.dt.tz_convert("Asia/Bahrain").map(lambda t: t.isoformat())
    telemetry["temp_c"], telemetry["pressure_hpa"] = table["temperature"], table["pressure"]
    telemetry["height_m"] = np.linspace(100, 0, len(table))
    telemetry.to_csv(out.path("telemetry.csv"), index=False)
    release = start.iloc[0] + pd.Timedelta(seconds=truth["release_t_s"])
    landing = start.iloc[0] + pd.Timedelta(seconds=truth["landing_t_s"])
    stamp = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
    out.json("flight.json", {
        "run_id": "SYNTHETIC", "kind": "drop", "flight_detected": True, "detection_method": "auto",
        "start_utc": stamp(start.iloc[0]), "end_utc": stamp(start.iloc[-1]),
        "release_utc": stamp(release), "landing_utc": stamp(landing),
        "release_height_m": {"value": 100.0, "uncertainty": 0.5, "reason": None},
        "descent_rate_ms": {"value": 7.0, "uncertainty": 0.2, "n": 12, "reason": None},
        "packets_received": len(table), "packet_delivery": {"value": None, "reason": "synthetic"},
        "notes": []})
    photos = []
    for i in range(3):
        for kind, value in [("images", 90), ("thumbs", 90)]:
            write_png(out.path(f"{kind}/s{i}.jpg"), np.full((48, 64, 3), value + 40 * i, np.uint8))
        write_png(out.path(f"overlays/s{i}.png"), classes(30, 48))
        photos.append({"file": f"images/s{i}.jpg", "thumb": f"thumbs/s{i}.jpg",
                       "class_overlay": f"overlays/s{i}.png",
                       "time_utc": stamp(release + pd.Timedelta(seconds=i)),
                       "time_source": "synthetic", "time_uncertainty_s": 0.5,
                       "height_m": 90.0 - 7 * i, "height_uncertainty_m": 3.5, "contrast": 0.2,
                       "low_contrast": False, "rh_context_pct": None, "kept": True,
                       "reject_reason": None, "thumbnail_received": True})
    out.json("images.json", photos)
    out.json("mosaic/summary.json", {
        "status": "ok", "reason": None, "frames_used": 3, "frames_not_aligned": 0,
        "weighting": "1 / height", "limits": ["Synthetic limit text."],
        "class_fractions": {"water": 0.5, "built_up": 0.5, "bare_reclaimed": None,
                            "vegetation": None, "other": None, "shade": None}})
    for name in ("composite_median", "composite_lowest"):
        write_png(out.path(f"mosaic/{name}.png"), np.full((48, 64, 3), 120, np.uint8))
    write_png(out.path("mosaic/fused_classes.png"), classes(30, 48))
    panels = []
    for source, size in [("cansat", 0.5), ("sentinel2", 10), ("landsat", 30)]:
        name = f"scales/p1_{source}.png"
        write_png(out.path(name), classes(30))
        panels.append({"label": f"Synthetic {source}", "resolution_m": size, "file": name,
                       "source": source})
    out.json("scales/index.json", [{"id": "p1", "caption": "Synthetic patch", "panels": panels}])
    out.csv("scales/fractions.csv", pd.DataFrame(
        [{"patch_id": "p1", "resolution_m": size, "source": source, "class": n, "fraction": 0.2}
         for source, size in [("cansat", 0.5), ("sentinel2", 10), ("landsat", 30)]
         for n in C.CLASS_IDS]))
    out.csv("coast_sometimes_water.csv", pd.DataFrame(
        [{"quantity": "sometimes-water area, before epoch (ha)", "value": 60.0},
         {"quantity": "of which inside sometimes-water in either epoch (%)", "value": float("nan")}]))
    out.csv("coast_yearly_spread.csv", pd.DataFrame(
        [{"year": y, "scenes": 3, "water_pct_min": 60.0 + y % 3, "water_pct_median": 63.0,
          "water_pct_max": 66.0} for y in range(2000, 2005)]))
    out.json("coast.json", {"tide_status": "not measured", "tide_note": "not measured: no tide table.",
                            "sometimes_water_band": [0.2, 0.8]})
    for source in C.COMPARISON_SOURCES:
        names = list(C.CLASS_IDS)
        out.csv(f"comparison/agreement_{source}.csv", pd.DataFrame([
            {"satellite_class": c, "pixels": 40, **{f"count_{n}": 10 for n in names},
             **{f"pct_{n}": 25.0 for n in names}} for c in C.SATELLITE_CLASSES]))
        out.csv(f"comparison/inside_pixels_{source}.csv", pd.DataFrame([
            {"satellite_class": c, "pixels": 40, **{f"mean_fraction_{n}": 1 / len(names) for n in names}}
            for c in C.SATELLITE_CLASSES]))
        out.csv(f"comparison/purity_summary_{source}.csv", pd.DataFrame([
            {"satellite_class": c, "pixels": 40, "share_pure": 0.2, "share_mixed": 0.3}
            for c in C.SATELLITE_CLASSES]))
    out.json("comparison/summary.json", {
        "drop_date": "2026-12-10", "notes": ["Synthetic note."],
        "label_warning": "CanSat labels partly seeded from the satellite map: agreement may be inflated",
        "human_only": {"status": "not measured", "reason": "fewer than 10 images have hand labels"},
        "sources": {"sentinel2": {"status": "measured", "resolution_m": 10, "pixels": 40,
                                  "scene_dates": ["2026-08-11", "2026-10-30"], "scenes": 16,
                                  "gap_days": [41, 121], "agreement_all": 0.5,
                                  "agreement_without_other_and_shade": 0.6, "mappable_pixels": 30,
                                  "misregistration_m": 5.0, "agreement_range_all": [0.4, 0.55],
                                  "misregistration_wider_than_difference": True},
                    "landsat": {"status": "too few satellite pixels to compare",
                                "reason": "3 covered pixels"}}})
    if twin:
        from altair_post.export import twin_files
        twin_files(out, twin_export(folder, twin))
    explorer_files(out)
    out.json("manifest.json", {"schema_version": C.SCHEMA_VERSION,
                               "built_at": "2000-01-01T00:00:00Z", "git_commit": "synthetic",
                               "data_kind": "synthetic", "run_id": "SYNTHETIC",
                               "files": [f for f in out.files if f != "manifest.json"]})
    validate(folder)
    return folder


if __name__ == "__main__":
    print(make_fixture(sys.argv[1]))
