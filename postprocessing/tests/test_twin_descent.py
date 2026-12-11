"""Descent twin, on SYNTHETIC data and hand-computed values."""

import math

import numpy as np
import pandas as pd
import pytest

from altair_post.flight import analyse
from altair_post.ingest import load_run
from altair_post.pipeline import run_pipeline
from altair_post.qc import add_flags
from altair_post.twin.descent import (distance, fall_time, fit_run, mean_speed, run_descent_twin,
                                      speed, terminal_speed)
from synthetic import synthetic_dynamic_drop

G = 9.81


def test_terminal_speed_hand_computed():
    # m = 0.5 kg, rho = 1.225, Cd = 0.75 on a 0.696 m circle: sqrt(2*0.5*9.81 / 0.349555)
    area = math.pi / 4 * 0.696 ** 2
    assert terminal_speed(0.5, 0.75 * area, 1.225, G) == pytest.approx(5.2977, abs=0.002)


def test_speed_and_distance_limits():
    vt = 6.0
    assert speed(0.0, vt, G) == 0.0
    assert speed(200.0, vt, G) == pytest.approx(vt, abs=1e-9)   # t -> infinity gives v_t
    # far from the start the fall is a straight line at v_t, offset by v_t^2 ln2 / g
    far = distance(500.0, vt, G)
    assert far == pytest.approx(vt * 500 - vt ** 2 * math.log(2) / G, rel=1e-9)
    # small times: free fall, s = g t^2 / 2
    assert distance(0.01, vt, G) == pytest.approx(0.5 * G * 0.01 ** 2, rel=1e-3)


@pytest.mark.parametrize("height", [10.0, 100.0, 5000.0])
def test_fall_time_inverts_distance(height):
    assert distance(fall_time(height, 7.0, G), 7.0, G) == pytest.approx(height, rel=1e-9)


def test_mean_speed_is_between_zero_and_terminal():
    average = mean_speed(1.0, 10.0, 7.0, G)
    assert 0 < average < 7.0


def test_no_run_gives_a_table_and_no_made_up_mass(config):
    settings = config["twin"]["descent"]       # the team's real values removed: nothing measured
    settings.update(mass_kg=None, canopy_diameter_m=None, area_reference=None,
                    drag_coefficient=None, mass_kg_candidates=[0.2697, 0.5, 0.572, 0.687])
    result, files = run_descent_twin(config)
    assert result["enabled"] and result["fit"] is None
    table = result["prediction"]
    assert set(table["mass_source"]) == {"team document, not measured"}
    assert set(table["mass_kg"]) == {0.2697, 0.5, 0.572, 0.687}
    assert set(table["height_m"]) == {50.0, 100.0, 150.0, 200.0}
    assert set(table["height_source"]) == {"example height, not a plan"}
    assert {"twin.descent.mass_kg", "twin.descent.drag_coefficient", "release_height_m"} <= set(result["needs"])
    text = next(p for p in files if p.name == "twin_descent.md").read_text(encoding="utf-8")
    assert "not measured" in text and "Limits" in text and "MCR parachute estimate: 3.83" in text


def test_known_mass_is_used_and_labelled(config):
    config["twin"]["descent"]["mass_kg"] = 0.45
    result, _ = run_descent_twin(config)
    first = result["prediction"].iloc[0]
    assert first["mass_kg"] == 0.45 and first["mass_source"] == "configured mass_kg"
    assert "twin.descent.mass_kg" not in result["needs"]


def test_configured_drag_needs_all_three(config):
    settings = config["twin"]["descent"]
    settings.update(canopy_diameter_m=0.7, drag_coefficient=0.8, area_reference="flat")
    result, _ = run_descent_twin(config)
    assert result["prediction"]["drag_source"].eq("configured").any()


def test_camera_footprint_not_measured_without_fov(config):
    result, files = run_descent_twin(config)
    assert "camera.hfov_deg" in next(p for p in files if p.name == "twin_state.json").read_text(encoding="utf-8")
    config["camera"]["hfov_deg"] = 60.0
    config["twin"]["descent"]["image_width_px"] = 640
    _, files = run_descent_twin(config)
    camera = pd.read_csv(next(p for p in files if p.name == "twin_descent_camera.csv"))
    assert camera["footprint_width_m"].iloc[1] == pytest.approx(2 * 100 * math.tan(math.radians(30)))
    assert camera["gsd_cm"].iloc[1] == pytest.approx(200 * 100 * math.tan(math.radians(30)) / 640)


def write_dynamic_run(config, **options):
    table, truth = synthetic_dynamic_drop(**options)
    folder = config["paths"]["runs"] / "SYNTHETIC-dynamic"
    folder.mkdir()
    table.to_csv(folder / "telemetry.csv", index=False)
    return "SYNTHETIC-dynamic", truth


@pytest.mark.parametrize("speed_ms", [5.0, 7.0, 9.0])
def test_fit_recovers_terminal_speed(config, speed_ms):
    run_id, truth = write_dynamic_run(config, release_height_m=150.0, terminal_speed_ms=speed_ms)
    table, info = load_run(run_id, config)
    table, flight = analyse(add_flags(table, config), info["flight_log"], config)
    fit = fit_run(table, flight, config["twin"]["descent"])
    assert fit["value"] == pytest.approx(speed_ms, abs=0.6)
    assert fit["terminal_speed_halfwidth_ms"] > 0 and fit["n"] >= 4
    assert fit["release_height_m"] == pytest.approx(150.0, abs=4)


def test_whole_run_through_the_pipeline(config):
    config["twin"]["descent"]["canopy_alternatives"] = []   # three CDR examples plus the configured one
    run_id, truth = write_dynamic_run(config, release_height_m=150.0, terminal_speed_ms=7.0)
    results, files = run_pipeline(run_id, config)
    twin = results["twin_descent"]
    assert twin["fit"]["value"] == pytest.approx(7.0, abs=0.6)
    assert results["flight"]["release_height_m"]["value"] == pytest.approx(150, abs=5)
    # a measured density replaces the configured one
    assert twin["density"] == pytest.approx(1015 * 100 / (287.05 * 298.15), rel=0.02)
    names = {p.name for p in files}
    assert {"twin_descent.md", "twin_descent_fit.png", "twin_descent_drag_area.csv",
            "twin_descent_check.csv", "twin_descent_samples.csv", "twin_state.json", "twin_anchors.csv"} <= names
    assert twin["status"] == "fit_supported"
    check = twin["check"]
    assert check["flagged"].dtype == bool and len(check) == 10
    # the measured rate is close to the twin that matches it, and far from the others
    assert check["difference_ms"].abs().min() < 1.5 and check["flagged"].any()


def test_no_flight_is_not_measured(config):
    from synthetic import write_run
    run_id, _ = write_run(config["paths"]["runs"], drop=False)
    results, _ = run_pipeline(run_id, config)
    twin = results["twin_descent"]
    assert twin["fit"] is None and twin["status"] == "prediction_only"
    assert "no drop" in twin["reasons"][0]
    assert twin["check"] is None and len(twin["prediction"]) > 0


def test_too_few_points_is_not_fitted(config):
    run_id, _ = write_dynamic_run(config, release_height_m=20.0, terminal_speed_ms=12.0,
                                  interval_s=2.0)
    table, info = load_run(run_id, config)
    table, flight = analyse(add_flags(table, config), info["flight_log"], config)
    fit = fit_run(table, flight, config["twin"]["descent"])
    if flight["detected"]:
        assert fit["value"] is None or fit["n"] >= config["twin"]["descent"]["min_fit_points"]
