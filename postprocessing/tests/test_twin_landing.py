"""Landing twin, on SYNTHETIC wind with answers worked out by hand."""

import numpy as np
import pytest

from altair_post.pipeline import run_pipeline
from altair_post.twin import descent, landing
from synthetic import synthetic_dynamic_drop, write_synthetic_power

G = 9.81


def calm_config(config, speed=5.0, from_deg=270.0):
    """No shear and no turbulence, so the drift is wind speed times fall time."""
    write_synthetic_power(config["paths"]["power"], speed_ms=speed, from_deg=from_deg)
    settings = config["twin"]["landing"]
    settings.update(shear_exponent=[0.0, 0.0], turbulence_sigma=0.0, samples=400)
    config["twin"]["descent"]["example_heights_m"] = [100]
    return settings


def test_wind_from_the_west_drifts_east_by_speed_times_fall_time(config):
    calm_config(config, speed=5.0, from_deg=270.0)
    result, _ = run_landing(config)
    row = result["summary"]
    option = result["state"]["options"][0]
    fall = float(row[(row["option"] == option) & (row["quantity"] == "fall time")]["value"].iloc[0])
    points = result["points"]
    points = points[points["option"] == option]
    assert points["east_m"].mean() == pytest.approx(5.0 * fall, rel=0.01)   # "from 270" blows east
    assert abs(points["north_m"].mean()) < 0.01 * 5.0 * fall


def test_wind_from_the_north_drifts_south(config):
    calm_config(config, speed=4.0, from_deg=0.0)
    result, _ = run_landing(config)
    points = result["points"]
    assert points["north_m"].mean() < -50 and abs(points["east_m"].mean()) < 1


def test_shear_increases_the_drift(config):
    calm_config(config)
    flat, _ = run_landing(config)
    config["twin"]["landing"]["shear_exponent"] = [0.3, 0.3]
    sheared, _ = run_landing(config)
    assert sheared["points"]["east_m"].mean() > flat["points"]["east_m"].mean()


def test_same_seed_gives_the_same_points(config):
    settings = calm_config(config)
    settings.update(shear_exponent=[0.1, 0.3], turbulence_sigma=0.25)
    a, _ = run_landing(config)
    b, _ = run_landing(config)
    assert a["points"].equals(b["points"])
    config["twin"]["landing"]["seed"] = 99
    c, _ = run_landing(config)
    assert not a["points"].equals(c["points"])


def test_ellipse_holds_its_share_of_samples():
    rng = np.random.default_rng(1)
    east, north = rng.normal(0, 30, 20000), rng.normal(0, 10, 20000)
    e = landing.ellipse(east, north, 0.95)
    assert e["semi_major_m"] == pytest.approx(30 * 5.991 ** 0.5, rel=0.03)
    inside = (east / e["semi_major_m"]) ** 2 + (north / e["semi_minor_m"]) ** 2 <= 1
    assert inside.mean() == pytest.approx(0.95, abs=0.01)


def test_missing_power_files_say_input_missing(config):
    result, files = run_landing(config)
    assert result["state"]["status"] == "input missing" and "POWER" in result["reason"] and not files


def test_examples_have_no_tower_shares_until_the_height_is_set(config):
    calm_config(config)
    example, _ = run_landing(config)
    assert example["state"]["example_heights"] and example["state"]["shares"] is None
    assert "release_height_m" in example["state"]["shares_reason"]
    config["release_height_m"] = 100.0
    known, _ = run_landing(config)
    shares = {s["radius_m"]: s["share"] for s in known["state"]["shares"]
              if s["option"] == known["state"]["options"][0]}
    assert shares[100] <= shares[200] <= shares[300]
    assert shares[300] == 1.0 or shares[300] > shares[100]   # 5 m/s for about 20 s drifts about 100 m


def test_shear_check_uses_the_data(config):
    calm_config(config)
    write_synthetic_power(config["paths"]["power"], speed_ms=5.0, speed50_ms=7.0)
    result, _ = run_landing(config)
    row = result["summary"][result["summary"]["quantity"].str.contains("shear exponent")]
    low, high = (float(x) for x in row["value"].iloc[0].split(" to "))
    assert low == high == pytest.approx(np.log(7 / 5) / np.log(5), abs=0.01)


def test_fitted_terminal_speed_is_used_when_the_fit_is_supported(config):
    calm_config(config)
    table, _ = synthetic_dynamic_drop(release_height_m=150.0, terminal_speed_ms=6.5)
    folder = config["paths"]["runs"] / "SYNTHETIC-landing"
    folder.mkdir()
    table.to_csv(folder / "telemetry.csv", index=False)
    results, files = run_pipeline("SYNTHETIC-landing", config)
    state = results["twin_descent"]["state"]
    assert state["landing"]["options"][0] == "fitted to this flight"
    assert "twin_landing_points.csv" in results["twin_descent"]["exports"]
    assert any(p.name == "twin_landing.md" for p in files)


def run_landing(config):
    descent_result, _ = descent.run_descent_twin(config)
    result, files = landing.run_landing_twin(config, descent_result)
    landing.attach(descent_result, result)
    return result, files
