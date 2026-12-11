"""File names, column names and class ids shared by the pipeline and the dashboard.

Standard library only: the dashboard imports this file and nothing else.
"""

SCHEMA_VERSION = "3.0"  # 3: map explorer files (src/altair_post/contracts.py)
DATA_KINDS = ["real", "synthetic"]
STATUSES = ["met", "not met", "not measured"]

# class PNGs hold these numbers; 0 means no data
# The satellite maps only ever hold the first four classes. "other" (glare, sky, unclear) and
# "shade" (ground in shadow, so its surface cannot be seen) exist only in CanSat photos.
CLASS_IDS = {"water": 1, "built_up": 2, "bare_reclaimed": 3, "vegetation": 4, "other": 5,
             "shade": 6}
SATELLITE_CLASSES = ("water", "built_up", "bare_reclaimed", "vegetation")
CANSAT_ONLY_CLASSES = ("other", "shade")
CLASS_LABELS = {"water": "Water", "built_up": "Built-up", "bare_reclaimed": "Bare or reclaimed",
                "vegetation": "Vegetation", "other": "Glare, sky or unclear",
                "shade": "Shade"}
CLASS_COLOURS = {"water": "#1F6091", "built_up": "#A8503F", "bare_reclaimed": "#D2A04C",
                 "vegetation": "#32A28A", "other": "#A7AFBD", "shade": "#5B4A7A"}

TELEMETRY_COLUMNS = [
    "run_id", "time_utc", "time_local", "t_rel_s", "packet_id", "temp_c", "rh_pct",
    "pressure_hpa", "alt_firmware_m", "height_m", "phase", "ax_g", "ay_g", "az_g",
    "gx_dps", "gy_dps", "gz_dps", "lat", "lon", "rail_5v", "rssi", "snr",
    "flag_gap", "flag_missing", "flag_no_fix", "flag_imu_limit", "flag_range", "flag_supply"]

CSV_COLUMNS = {
    "scorecard.csv": ["id", "criterion", "target", "measured", "status", "evidence", "reason"],
    "telemetry.csv": TELEMETRY_COLUMNS,
    "area_timeseries.csv": ["aoi", "year", "sensor", "months", "class", "area_ha", "fraction",
                            "ci_low", "ci_high", "n_scenes"],
    "change_matrix.csv": ["aoi", "from_epoch", "to_epoch", "from_class", "to_class", "area_ha",
                          "ci_low", "ci_high"],
    "accuracy.csv": ["epoch", "method", "class", "precision", "recall", "f1", "support",
                     "overall_accuracy", "kappa", "reference"],
    "scales/fractions.csv": ["patch_id", "resolution_m", "source", "class", "fraction"],
    "coast_sometimes_water.csv": ["quantity", "value"],
    "coast_yearly_spread.csv": ["year", "scenes", "water_pct_min", "water_pct_median",
                                "water_pct_max"],
    "twin_candidates.csv": ["mass_kg", "mass_source", "drag_option", "drag_source",
                            "area_reference", "cd", "area_m2", "drag_area_m2",
                            "terminal_speed_ms", "height_m", "height_source", "fall_time_s",
                            "mean_speed_ms", "images_at_target_rate"],
    "twin_flight.csv": ["t_s", "height_m", "model_height_m", "height_residual_m", "speed_ms",
                        "model_speed_ms", "speed_residual_ms", "flagged"],
    "twin_whatif.csv": ["mass_kg", "drag_area_m2", "terminal_speed_ms", "fall_time_s",
                        "images_at_target_rate", "height_m"],
    "twin_curves.csv": ["mass_kg", "drag_area_m2", "t_s", "height_m", "speed_ms"],
    "twin_anchors.csv": ["anchor", "quantity", "measured", "twin", "difference", "unit",
                         "status", "note"],
    "twin_landing_points.csv": ["option", "height_m", "east_m", "north_m"],
    "twin_landing_summary.csv": ["option", "height_m", "height_source", "quantity", "value",
                                 "unit", "note"],
}

COMPARISON_SOURCES = ("sentinel2", "landsat")
_ALL = list(CLASS_IDS)
for _source in COMPARISON_SOURCES:
    CSV_COLUMNS[f"comparison/agreement_{_source}.csv"] = (
        ["satellite_class", "pixels"] + [f"count_{n}" for n in _ALL] + [f"pct_{n}" for n in _ALL])
    CSV_COLUMNS[f"comparison/inside_pixels_{_source}.csv"] = (
        ["satellite_class", "pixels"] + [f"mean_fraction_{n}" for n in _ALL])
    CSV_COLUMNS[f"comparison/purity_summary_{_source}.csv"] = [
        "satellite_class", "pixels", "share_pure", "share_mixed"]

JSON_KEYS = {
    "manifest.json": ["schema_version", "built_at", "git_commit", "data_kind", "run_id", "files"],
    "flight.json": ["run_id", "kind", "flight_detected", "detection_method", "start_utc",
                    "end_utc", "release_utc", "landing_utc", "release_height_m",
                    "descent_rate_ms", "packets_received", "packet_delivery", "notes"],
    "mosaic/summary.json": ["status", "reason"],
    "comparison/summary.json": ["sources", "drop_date", "notes", "label_warning", "human_only"],
    "coast.json": ["tide_status", "tide_note", "sometimes_water_band"],
    "twin_state.json": ["schema", "run_id", "built_utc", "status", "status_text", "descent",
                        "landing", "limits", "can_claim", "cannot_claim", "needs"],
}
IMAGE_KEYS = ["file", "thumb", "class_overlay", "time_utc", "time_source", "time_uncertainty_s",
              "height_m", "height_uncertainty_m", "contrast", "low_contrast", "rh_context_pct", "kept",
              "reject_reason", "thumbnail_received"]
MAP_KEYS = ["id", "file", "kind", "aoi", "epoch", "epoch_label", "sensor", "scene_dates",
            "pixel_size_m", "crs", "bounds_latlon"]

# ---------------------------------------------------------------- map explorer (schema 3)
# Files in outputs/dashboard/explorer/ and beside it; agreed in src/altair_post/contracts.py.

FINDING_STATUSES = ["supported", "not supported", "not measured", "unreliable", "measured"]
FINDING_KEYS = ["id", "title", "value", "unit", "low", "high", "status", "evidence", "caveat"]
# Optional: "informs", the decision a measured finding can inform (null when not measured).
FINDING_IDS = ["h1_water", "h1_developed", "heat_reclaimed", "heat_december", "control_noise",
               "projection_reclaimed", "projection_all_land", "vegetation_check", "h2_cansat",
               "accuracy"]
LAYER_KEYS = ["id", "mode", "group", "title", "year", "epoch", "season", "png", "bounds_lonlat",
              "legend", "source", "caveat", "reliable"]
LAYER_MODES = ["then_now", "heat", "what_if", "drop", "evidence"]
LAYER_GROUPS = ["true_colour", "classes", "water", "change", "heat", "relative_heat",
                "projection", "reclaimed", "control", "priority", "index"]
TRANSITION_CODES = {0: "none or unknown", 1: "stable water", 2: "stable land",
                    3: "water to built-up", 4: "water to bare/reclaimed",
                    5: "water to vegetation", 6: "land to water"}
NOT_MEASURED_I16 = -32768
# Files that hold only numbers as base64 arrays (skipped by the email check)
BASE64_FILES = ["explorer/pixels.json", "explorer/whatif.json", "explorer/drop_history.json"]
JSON_KEYS.update({
    "explorer/grid.json": ["crs", "resolution_m", "width", "height", "bounds_utm",
                           "bounds_lonlat", "epochs", "control_aoi", "aoi_name"],
    "explorer/pixels.json": ["years", "classes_u8", "lst_cK_i16", "transition_u8",
                             "reclaimed_u8"],
    "explorer/whatif.json": ["status", "model", "targets", "delta_cK_i16", "rmse_k", "caveats"],
    "explorer/drop_history.json": ["past_decembers", "ground"],
})
# Tables copied unchanged from other stages: the explorer relies on these columns at least.
EXPLORER_CSV_REQUIRED = {
    "thermal_class_summary.csv": ["area", "season", "epoch", "class", "lst_median_c", "ci_low_c",
                                  "ci_high_c", "relative_heat_c", "n_scenes", "n_pixels"],
    "thermal_transitions.csv": ["area", "season", "group", "before_lst_c", "after_lst_c",
                                "change_vs_stable_land_c", "vs_stable_ci_low_c",
                                "vs_stable_ci_high_c", "n_pixels"],
    "thermal_yearly.csv": ["season", "year", "place", "lst_median_c", "n_scenes"],
    "projection_shares.csv": ["area", "scheme", "year", "class", "share", "ci_low", "ci_high",
                              "kind", "reliable"],
    "twin_coast_model.csv": ["model", "cv_r2", "cv_rmse_k", "role"],
    "twin_coast_scenarios.csv": ["scenario", "from", "to", "share", "status"],
    "control_change.csv": ["method", "class", "change_ha", "area"],
    "control_scan.csv": ["name", "lat", "lon", "water_to_land_ha", "land_to_water_ha", "verdict"],
    "environment_windows.csv": ["period", "quantity", "sensor", "status", "reason", "flags",
                                "window_start_s", "window_end_s", "median", "std",
                                "slope_per_min", "readings", "settle_s", "search_rise_c"],
    "environment_comparison.csv": ["comparison", "quantity", "cansat_value", "other_value",
                                   "difference", "tolerance", "verdict", "reason"],
    "transect_stops.csv": ["time_utc", "lat", "lon", "site_type", "temp_c", "rh_pct",
                           "surface_ir_c", "instrument", "note", "thermal_group", "lst_aug_oct_c",
                           "relative_heat_aug_oct_c", "satellite_note_aug_oct", "lst_december_c",
                           "relative_heat_december_c", "satellite_note_december"],
    "thermal_link.csv": ["place", "source_of_position", "class", "lst_aug_oct_c",
                         "lst_december_c", "relative_heat_c", "thermal_pixels", "cansat_air_c",
                         "power_air_c", "note"],
}
