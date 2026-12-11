"""SYNTHETIC drop generator. Test use only: nothing here is measured data."""

import json

import numpy as np
import pandas as pd

from altair_post import G, R_D


def synthetic_drop(release_height_m=100.0, descent_rate_ms=7.0, ground_hpa=1015.0,
                   temp_c=25.0, interval_s=1.0, ground_s=60.0, carry_s=90.0,
                   noise_hpa=0.0, humidity=True, gps=True, counter=False,
                   remove_packets=(), drop=True, seed=0, after_s=None, after_temp=None,
                   after_rh=None, sensor_noise=0.0):
    """Return (table in Mission Control format, truth dictionary).

    after_s: seconds on the ground after landing (default ground_s).
    after_temp / after_rh: what the sensor does after landing, either
    {"final": value, "tau": seconds} (slow approach to a new level) or
    {"rate_per_min": value} (steady rise, e.g. sun heating). None keeps it constant.
    """
    rng = np.random.default_rng(seed)
    fall_s = release_height_m / descent_rate_ms
    release_t = ground_s + carry_s + 20.0  # 20 s waiting at the top
    landing_t = release_t + fall_s
    t = np.arange(0.0, landing_t + (ground_s if after_s is None else after_s), interval_s)
    if drop:
        height = np.interp(t, [0, ground_s, ground_s + carry_s, release_t, landing_t],
                           [0, 0, release_height_m, release_height_m, 0])
    else:
        height = np.zeros_like(t)
    kelvin = temp_c + 273.15
    pressure = ground_hpa * np.exp(-G * height / (R_D * kelvin))
    pressure += rng.normal(0, noise_hpa, len(t))

    start = pd.Timestamp("2000-01-01T08:00:00Z")  # obviously not a real date
    times = start + pd.to_timedelta(t, "s")
    temperature = after_landing(t, landing_t, temp_c, after_temp) + rng.normal(0, sensor_noise, len(t))
    moisture = after_landing(t, landing_t, 50.0, after_rh) + rng.normal(0, sensor_noise, len(t))
    table = pd.DataFrame({
        "time": times.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "Z",
        "temperature": temperature,
        "humidity": moisture if humidity else np.nan,
        "pressure": pressure,
        "altitude": 44330 * (1 - (pressure / 1013.25) ** 0.1903),
        "ax": 0.0, "ay": 0.0, "az": 0.0, "gx": 0.0, "gy": 0.0, "gz": 0.0,
        "latitude": 26.2 if gps else 0.0,
        "longitude": 50.6 if gps else 0.0,
        "batteryVoltage": 4.9, "batteryPercent": 98, "rssi": np.nan, "snr": np.nan,
    })
    if counter:
        table["packet_no"] = np.arange(len(table))
    table = table.drop(index=list(remove_packets)).reset_index(drop=True)
    truth = {"release_height_m": release_height_m, "descent_rate_ms": descent_rate_ms,
             "ground_hpa": ground_hpa, "temp_c": temp_c, "release_t_s": release_t,
             "landing_t_s": landing_t, "packets_sent": len(t), "drop": drop}
    return table, truth


def after_landing(t, landing_t, level, model):
    """SYNTHETIC sensor value: constant, then a change starting at landing."""
    values = np.full(len(t), float(level))
    if model is None:
        return values
    since = np.maximum(t - landing_t, 0.0)
    if "tau" in model:
        return model["final"] + (level - model["final"]) * np.exp(-since / model["tau"])
    return values + model["rate_per_min"] * since / 60.0


def write_run(runs_dir, run_id="SYNTHETIC-drop", **options):
    table, truth = synthetic_drop(**options)
    folder = runs_dir / run_id
    folder.mkdir(parents=True)
    table.to_csv(folder / "telemetry.csv", index=False)
    (folder / "SYNTHETIC.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
    return run_id, truth


def synthetic_dynamic_drop(release_height_m=100.0, terminal_speed_ms=7.0, ground_hpa=1015.0,
                           temp_c=25.0, interval_s=1.0, ground_s=60.0, carry_s=90.0, gravity=9.81):
    """SYNTHETIC drop that speeds up from rest under quadratic drag (the twin's own model).

    Same table format as synthetic_drop. The fall is generated from the closed form, so a
    fit must give back terminal_speed_ms.
    """
    from altair_post.twin.descent import distance, fall_time

    fall_s = float(fall_time(release_height_m, terminal_speed_ms, gravity))
    release_t = ground_s + carry_s + 20.0
    landing_t = release_t + fall_s
    t = np.arange(0.0, landing_t + ground_s, interval_s)
    carry = np.interp(t, [0, ground_s, ground_s + carry_s, release_t],
                      [0, 0, release_height_m, release_height_m])
    height = np.where(t < release_t, carry,
                      np.maximum(release_height_m - distance(t - release_t, terminal_speed_ms,
                                                             gravity), 0.0))
    pressure = ground_hpa * np.exp(-G * height / (R_D * (temp_c + 273.15)))
    times = pd.Timestamp("2000-01-01T08:00:00Z") + pd.to_timedelta(t, "s")
    table = pd.DataFrame({
        "time": times.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "Z",
        "temperature": temp_c, "humidity": 50.0, "pressure": pressure,
        "altitude": 44330 * (1 - (pressure / 1013.25) ** 0.1903),
        "ax": 0.0, "ay": 0.0, "az": 0.0, "gx": 0.0, "gy": 0.0, "gz": 0.0,
        "latitude": 26.2, "longitude": 50.6, "batteryVoltage": 4.9, "batteryPercent": 98,
        "rssi": np.nan, "snr": np.nan})
    truth = {"release_height_m": release_height_m, "terminal_speed_ms": terminal_speed_ms,
             "release_t_s": release_t, "landing_t_s": landing_t}
    return table, truth


def write_synthetic_power(folder, speed_ms=5.0, from_deg=270.0, years=(2016, 2017), speed50_ms=None):
    """SYNTHETIC NASA POWER style files: every hour of 1 to 31 December has the same wind."""
    folder.mkdir(parents=True, exist_ok=True)
    for year in years:
        rows = ["YEAR,MO,DY,HR,WS10M,WD10M,WS50M,WD50M,T2M,RH2M,QV2M,PS,ALLSKY_SFC_SW_DWN"]
        rows += [f"{year},12,{day},{hour},{speed_ms},{from_deg},{speed50_ms or speed_ms},{from_deg},"
                 f"20.0,60.0,10.0,101.3,0.0" for day in range(1, 32) for hour in range(24)]
        header = ["-BEGIN HEADER-", "SYNTHETIC test file, not NASA POWER data",
                  f"Dates (month/day/year): 12/01/{year} through 12/31/{year} in UTC",
                  "Elevation from MERRA-2: Average for 0.5 x 0.625 degree lat/lon region = 2.82 meters",
                  "-END HEADER-"]
        (folder / f"SYNTHETIC_power_{year}-12.csv").write_text("\n".join(header + rows) + "\n", encoding="utf-8")
