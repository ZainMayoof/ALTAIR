"""Steady ground windows for temperature and humidity, on SYNTHETIC drops."""

import numpy as np
import pandas as pd
import pytest

from altair_post import environment
from altair_post.environment import fit_step, ground_comparisons, ground_windows, response
from altair_post.flight import analyse
from altair_post.ingest import load_run
from altair_post.qc import add_flags
from synthetic import write_run

LONG = {"after_s": 300.0}  # 5 minutes on the ground after landing


def flown(config, run_id="SYNTHETIC-drop", **options):
    run_id, truth = write_run(config["paths"]["runs"], run_id=run_id, **options)
    table, info = load_run(run_id, config)
    table, result = analyse(add_flags(table, config), info["flight_log"], config)
    return table, result, truth


def row(windows, period, quantity):
    return windows[(windows["period"] == period) & (windows["quantity"] == quantity)].iloc[0]


def test_slow_sensor_settles_and_is_accepted(config):
    table, result, truth = flown(config, after_temp={"final": 31.0, "tau": 10.0},
                                 after_rh={"final": 40.0, "tau": 10.0}, **LONG)
    windows = ground_windows(table, result, config)
    settle = config["environment"]["ground_window"]["settle_s"]
    temp, rh = row(windows, "after landing", "temp_c"), row(windows, "after landing", "rh_pct")
    assert temp["status"] == "accepted" and rh["status"] == "accepted"
    assert temp["window_start_s"] >= result["landing_t_s"] + settle
    assert temp["median"] == pytest.approx(31.0, abs=0.2)
    assert rh["median"] == pytest.approx(40.0, abs=1.0)
    assert temp["sensor"] == "BMP180" and rh["sensor"] == "DHT11"
    assert row(windows, "before release", "temp_c")["status"] == "accepted"
    assert list(windows.columns) == environment.WINDOW_COLUMNS


def test_sun_heating_is_not_steady_and_flagged(config):
    # The instructions used 0.5 degC/min here, but that is below their own steady limit
    # (0.6 degC/min), so it is accepted with a heating warning. 1.0 degC/min, no plateau:
    table, result, _ = flown(config, after_temp={"rate_per_min": 1.0}, **LONG)
    temp = row(ground_windows(table, result, config), "after landing", "temp_c")
    assert temp["status"] == "not steady"
    assert temp["flags"] == "heating" and "enclosure" in temp["reason"]
    assert temp["search_rise_c"] > 0


def test_slow_heating_still_passes_with_a_warning(config):
    table, result, _ = flown(config, after_temp={"rate_per_min": 0.3}, **LONG)
    temp = row(ground_windows(table, result, config), "after landing", "temp_c")
    assert temp["status"] == "accepted"
    assert temp["flags"] == "heating" and temp["reason"].startswith("warning")


def test_empty_humidity_does_not_touch_temperature(config):
    table, result, _ = flown(config, humidity=False, **LONG)
    windows = ground_windows(table, result, config)
    assert (windows.loc[windows["quantity"] == "rh_pct", "status"] == "not measured").all()
    assert (windows.loc[windows["quantity"] == "temp_c", "status"] == "accepted").all()


def test_packet_gaps_give_too_few_readings(config):
    table, result, _ = flown(config, **LONG)
    landing = result["landing_t_s"]
    # keep only every third packet after landing: 20 readings per 60 s window
    keep = (table["t_rel_s"] <= landing) | (table.index % 3 == 0)
    windows = ground_windows(table[keep].reset_index(drop=True), result, config)
    assert row(windows, "after landing", "temp_c")["status"] == "too few readings"


def test_no_flight_uses_first_and_last_periods(config):
    table, result, _ = flown(config, drop=False, after_temp={"rate_per_min": 2.0}, **LONG)
    assert not result["detected"]
    windows = ground_windows(table, result, config)
    assert set(windows["period"]) == {"first period", "last period"}
    assert row(windows, "first period", "temp_c")["status"] == "accepted"
    # the synthetic "landing" time still drives the rise, so the end is not steady
    assert row(windows, "last period", "temp_c")["status"] == "not steady"


def test_pressure_results_are_unchanged(config):
    """Values recorded from flight.py before the ground-window change (8 Dec 2026)."""
    table, result, _ = flown(config)
    assert result["ground"]["after_hpa"] == pytest.approx(1015.0)
    assert result["release_height_m"]["value"] == pytest.approx(100.0, abs=1e-6)
    assert table["height_m"].sum() == pytest.approx(7215.0, abs=1e-6)
    _, hot, _ = flown(config, run_id="SYNTHETIC-warm", after_temp={"final": 31.0, "tau": 10.0},
                      **LONG)
    assert hot["ground"]["after_hpa"] == pytest.approx(1015.0)


# ---------------------------------------------------------------- comparisons

def windows_and_table(config):
    table, result, _ = flown(config, after_temp={"final": 31.0, "tau": 10.0},
                             after_rh={"final": 40.0, "tau": 10.0}, **LONG)
    return ground_windows(table, result, config), table


def reference(config, log, cache={}):
    key = str(config["paths"]["runs"])
    if key not in cache:
        cache[key] = windows_and_table(config)
    windows, table = cache[key]
    frame = ground_comparisons(windows, table, log, config)
    return frame.set_index(["comparison", "quantity"])


REF = "CanSat minus reference instrument"
LANDING_TIME = "2000-01-01T08:07:00Z"  # synthetic clock; the after-landing window is near here


def with_accuracy(config, temp=0.5):
    config["environment"]["accuracy"]["bmp180_temp_c"] = temp
    return config


def test_reference_within_and_outside_tolerance(config):
    with_accuracy(config)
    log = {"reference_temperature_c": 31.3, "reference_time_utc": LANDING_TIME,
           "reference_location": "landing", "reference_accuracy_temp_c": 0.5}
    found = reference(config, log).loc[(REF, "temp_c")]
    assert found["verdict"] == "consistent within stated accuracy"
    assert found["tolerance"] == pytest.approx(np.sqrt(0.5))
    log["reference_temperature_c"] = 33.0
    assert reference(config, log).loc[(REF, "temp_c"), "verdict"] == \
        "differs by more than the stated accuracy"


def test_reference_without_accuracy_gives_no_verdict(config):
    log = {"reference_rh_pct": 41.0, "reference_time_utc": LANDING_TIME,
           "reference_location": "landing"}
    found = reference(config, log).loc[(REF, "rh_pct")]
    assert found["verdict"] == "no verdict: accuracy not set"
    assert found["difference"] == pytest.approx(-1.0, abs=1.0)


def test_reference_too_far_in_time_or_wrong_place(config):
    with_accuracy(config)
    log = {"reference_temperature_c": 31.0, "reference_time_utc": "2000-01-01T09:00:00Z",
           "reference_location": "landing", "reference_accuracy_temp_c": 0.5}
    found = reference(config, log).loc[(REF, "temp_c")]
    assert found["verdict"] == "not measured" and "from the window" in found["reason"]
    log.update(reference_time_utc=LANDING_TIME, reference_location="roof")
    assert reference(config, log).loc[(REF, "temp_c"), "verdict"] == "not measured"


def test_before_and_after_comparison(config):
    with_accuracy(config)
    found = reference(config, {}).loc[("after landing minus before release", "temp_c")]
    assert found["difference"] == pytest.approx(6.0, abs=0.2)
    assert found["verdict"] == "differs by more than sensor accuracy"
    assert "different places" in found["reason"]


# ---------------------------------------------------------------- settle tool

def test_settle_fit_recovers_tau():
    rng = np.random.default_rng(1)
    t = np.arange(0, 300.0, 1.0)
    values = response(t, 24.0, 30.0, 25.0) + rng.normal(0, 0.1, t.size)
    tau, error = fit_step(t, values)
    assert tau == pytest.approx(25.0, rel=0.2)
    assert error is not None and error > 0


def test_settle_tool_without_step(config):
    run_id, _ = write_run(config["paths"]["runs"])
    assert environment.settle_test(run_id, config).startswith("no step")


def test_settle_tool_with_step(config):
    run_id, truth = write_run(config["paths"]["runs"], drop=False, after_s=300.0,
                              after_temp={"final": 22.0, "tau": 20.0})
    landing = pd.Timestamp("2000-01-01T08:00:00Z") + pd.to_timedelta(truth["landing_t_s"], "s")
    (config["paths"]["runs"] / run_id / "flight_log.yaml").write_text(
        f"step_time_utc: '{landing.isoformat()}'\n", encoding="utf-8")
    text = environment.settle_test(run_id, config)
    assert "tau 2" in text and "suggestion" in text
