"""SYNTHETIC explorer data, written in the shape of src/altair_post/contracts.py.

Nothing here is a measurement. It exists so that the explorer app can be built and
tested before (and independently of) the real export. Every file says "synthetic".

    python tests/make_explorer_fixture.py <folder> [--drop]

writes <folder>/ as if it were outputs/dashboard/. With --drop, the run is a
synthetic drop; without it, a ground test with no drop (like the 28 Nov run).
"""

import base64
import csv
import json
import sys
from pathlib import Path

import numpy as np
from matplotlib import image as mpimg

SIZE = 90                     # pixels per side (Landsat 30 m grid -> 2.7 km)
RES = 30.0
WEST, SOUTH, EAST, NORTH = 50.5680, 26.2350, 50.5950, 26.2595
YEARS = [*range(1986, 2003), 2009, *range(2011, 2027)]
CLASS_COLOURS = {0: "#bdbdbd", 1: "#0072b2", 2: "#d55e00", 3: "#f0e442", 4: "#009e73"}
CLASS_ITEMS = [{"value": 1, "label": "water", "colour": "#0072b2"},
               {"value": 2, "label": "built-up", "colour": "#d55e00"},
               {"value": 3, "label": "bare/reclaimed", "colour": "#f0e442"},
               {"value": 4, "label": "vegetation", "colour": "#009e73"}]
HEAT = ["#000004", "#3b0f70", "#8c2981", "#de4968", "#fe9f6d", "#fcfdbf"]
NOT_MEASURED = -32768


def b64(array):
    return base64.b64encode(np.ascontiguousarray(array).astype(array.dtype.newbyteorder("<"))
                            .tobytes()).decode("ascii")


def hex_rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def class_maps():
    """SYNTHETIC: old land in the south-west, sea elsewhere; reclamation 2003-2011."""
    rows, cols = np.mgrid[0:SIZE, 0:SIZE]
    old_land = rows + cols > 110
    island = ((rows - 30) ** 2 + (cols - 55) ** 2) < 15 ** 2
    maps = []
    for year in YEARS:
        m = np.where(old_land, 2, 1).astype(np.uint8)
        m[old_land & (cols < 30)] = 3
        m[old_land & (rows > 80) & (cols > 70)] = 4
        if year >= 2009:
            m[island] = 3
        if year >= 2016:
            m[island & (cols < 55)] = 2
        if year >= 2021:
            m[island & (rows > 38) & (cols > 60)] = 4
        maps.append(m)
    return np.stack(maps), island


def rgba_from_classes(m):
    out = np.zeros((*m.shape, 4), np.uint8)
    for value, colour in CLASS_COLOURS.items():
        out[m == value, :3] = hex_rgb(colour)
        out[m == value, 3] = 0 if value == 0 else 255
    return out


def rgba_from_values(values, low, high, colours):
    """Linear colour ramp; NaN becomes transparent."""
    stops = np.array([hex_rgb(c) for c in colours], float)
    t = np.clip((values - low) / (high - low), 0, 1) * (len(stops) - 1)
    i = np.minimum(np.floor(np.nan_to_num(t)).astype(int), len(stops) - 2)
    f = (np.nan_to_num(t) - i)[..., None]
    rgb = stops[i] * (1 - f) + stops[i + 1] * f
    out = np.zeros((*values.shape, 4), np.uint8)
    out[..., :3] = rgb.astype(np.uint8)
    out[..., 3] = np.where(np.isfinite(values), 255, 0)
    return out


def true_colour(m, seed):
    rng = np.random.default_rng(seed)
    base = {0: (190, 190, 190), 1: (34, 86, 92), 2: (176, 150, 128),
            3: (226, 206, 160), 4: (96, 128, 70)}
    out = np.zeros((*m.shape, 4), np.uint8)
    for value, rgb in base.items():
        noise = rng.normal(0, 8, (int((m == value).sum()), 3))
        out[m == value, :3] = np.clip(np.array(rgb) + noise, 0, 255)
    out[..., 3] = 255
    return out


def save_png(folder, name, rgba):
    path = folder / "explorer" / "layers" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    mpimg.imsave(path, rgba)
    return f"explorer/layers/{name}"


def layer(id_, mode, group, title, png, legend, year=None, epoch=None, season=None,
          caveat=None, reliable=True):
    return {"id": id_, "mode": mode, "group": group, "title": title, "year": year,
            "epoch": epoch, "season": season, "png": png,
            "bounds_lonlat": [WEST, SOUTH, EAST, NORTH], "legend": legend,
            "source": "SYNTHETIC test data", "caveat": caveat, "reliable": reliable}


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def make_fixture(folder, drop=False):
    folder = Path(folder)
    (folder / "explorer").mkdir(parents=True, exist_ok=True)
    maps, island = class_maps()
    rows, cols = np.mgrid[0:SIZE, 0:SIZE]
    before = maps[YEARS.index(1999)]
    after = maps[YEARS.index(2026)]
    class_legend = {"type": "categorical", "items": CLASS_ITEMS}

    layers = []
    for year, m in zip(YEARS, maps):
        png = save_png(folder, f"classes_{year}.png", rgba_from_classes(m))
        layers.append(layer(f"classes_{year}", "then_now", "classes", "Land cover", png,
                            class_legend, year=year,
                            caveat="Built-up and bare are often confused" if year > 2010 else None))
    for epoch, m, seed in [("before", before, 1), ("after", after, 2)]:
        png = save_png(folder, f"true_colour_{epoch}.png", true_colour(m, seed))
        layers.append(layer(f"true_colour_{epoch}", "then_now", "true_colour",
                            "Landsat true colour", png, None, epoch=epoch))

    # SYNTHETIC surface temperature: sea cool, land hot, reclaimed land hot.
    lst = {}
    for season, sea, land in [("aug_oct", 31.0, 44.0), ("december", 21.0, 24.0)]:
        for epoch, m, warm in [("before", before, 0.0), ("after", after, 2.5)]:
            values = np.where(m == 1, sea + warm, land + warm) + 0.04 * cols
            values = np.where(m == 4, values - 6, values).astype(float)
            lst[(season, epoch)] = values
            low, high = (25, 55) if season == "aug_oct" else (10, 35)
            png = save_png(folder, f"heat_{season}_{epoch}.png",
                           rgba_from_values(values, low, high, HEAT))
            layers.append(layer(f"heat_{season}_{epoch}", "heat", "heat", "Surface temperature",
                                png, {"type": "continuous", "min": low, "max": high, "unit": "°C",
                                      "colours": HEAT},
                                epoch=epoch, season=season,
                                caveat="Land surface, about 10:30 local; not air temperature"))
            relative = values - (sea + warm)
            png = save_png(folder, f"relative_{season}_{epoch}.png",
                           rgba_from_values(relative, -2, 18, HEAT))
            layers.append(layer(f"relative_{season}_{epoch}", "heat", "relative_heat",
                                "Surface heat above open sea", png,
                                {"type": "continuous", "min": -2, "max": 18, "unit": "°C",
                                 "colours": HEAT}, epoch=epoch, season=season))

    transition = np.zeros((SIZE, SIZE), np.uint8)
    transition[(before == 1) & (after == 1)] = 1
    transition[(before != 1) & (after != 1)] = 2
    transition[(before == 1) & (after == 2)] = 3
    transition[(before == 1) & (after == 3)] = 4
    transition[(before == 1) & (after == 4)] = 5
    change_colours = {1: "#c6dbef", 2: "#e6e6e6", 3: "#b2182b", 4: "#ef8a62", 5: "#1b7837"}
    rgba = np.zeros((SIZE, SIZE, 4), np.uint8)
    for value, colour in change_colours.items():
        rgba[transition == value, :3] = hex_rgb(colour)
        rgba[transition == value, 3] = 255
    png = save_png(folder, "change.png", rgba)
    layers.append(layer("change", "then_now", "change", "What changed", png,
                        {"type": "categorical", "items": [
                            {"value": 1, "label": "stable water", "colour": change_colours[1]},
                            {"value": 2, "label": "stable land", "colour": change_colours[2]},
                            {"value": 3, "label": "sea to built-up", "colour": change_colours[3]},
                            {"value": 4, "label": "sea to bare", "colour": change_colours[4]},
                            {"value": 5, "label": "sea to vegetation", "colour": change_colours[5]}]}))
    reclaimed = ((before == 1) & (after != 1)).astype(np.uint8)

    lon0, lat0 = WEST, NORTH
    lon_px = (EAST - WEST) / SIZE
    lat_px = (NORTH - SOUTH) / SIZE
    grid = {"synthetic": True, "crs": "EPSG:32639", "resolution_m": RES, "width": SIZE,
            "height": SIZE, "bounds_utm": [457000.0, 2902300.0, 459700.0, 2905000.0],
            "bounds_lonlat": [WEST, SOUTH, EAST, NORTH],
            "epochs": {"before": [1997, 2001], "after": [2022, 2026]},
            "control_aoi": "scan_26p091N_50p473E", "aoi_name": "bahrain_bay (synthetic)",
            "tower": {"lat": 26.2470, "lon": 50.5815}, "tower_confirmed": False}

    def cK(values):
        return b64(np.round(values * 100).astype("<i2"))

    pixels = {"synthetic": True, "years": YEARS, "classes_u8": b64(maps.astype(np.uint8)),
              "lst_cK_i16": {f"{s}_{e}": cK(v) for (s, e), v in lst.items()},
              "transition_u8": b64(transition), "reclaimed_u8": b64(reclaimed)}

    allowed = reclaimed.astype(bool) & (after != 1)
    deltas = {}
    for target, effect in [("vegetation", -4.5), ("built_up", 1.2), ("bare_reclaimed", 0.0)]:
        d = np.full((SIZE, SIZE), NOT_MEASURED, "<i2")
        here = allowed & (after != {"vegetation": 4, "built_up": 2, "bare_reclaimed": 3}[target])
        d[here] = np.round((effect + 0.01 * (rows[here] % 7)) * 100)
        deltas[target] = b64(d)
    whatif = {"synthetic": True, "status": "ok",
              "model": {"kind": "forest", "cv_r2": 0.70, "cv_rmse_k": 1.65, "gate": 0.5,
                        "note": "Chosen after seeing the results (synthetic note)"},
              "targets": ["vegetation", "built_up", "bare_reclaimed"],
              "delta_cK_i16": deltas, "rmse_k": 1.65,
              "caveats": ["Surface, Aug to Oct, about 10:30 local", "Not air temperature"]}

    findings = [
        {"id": "h1_water", "title": "Sea lost to land", "value": -608, "unit": "ha", "low": -620,
         "high": -572, "status": "supported", "evidence": "change_summary.md",
         "caveat": "Map areas; not yet checked against hand labels"},
        {"id": "h1_developed", "title": "Developed land gained", "value": 564, "unit": "ha",
         "low": 520, "high": 600, "status": "supported", "evidence": "change_summary.md",
         "caveat": "Built-up and bare are often confused; quote them together"},
        {"id": "heat_reclaimed", "title": "Summer surface heat on reclaimed land", "value": 12.0,
         "unit": "°C", "low": 9.4, "high": 13.6, "status": "supported",
         "evidence": "thermal_transitions.csv",
         "caveat": "Beyond the change on land that stayed land"},
        {"id": "heat_december", "title": "Winter surface heat on reclaimed land", "value": 3.0,
         "unit": "°C", "low": 1.1, "high": 4.6, "status": "unreliable",
         "evidence": "thermal_transitions.csv", "caveat": "Few clear December scenes"},
        {"id": "control_noise", "title": "Method noise on the control coast", "value": 14,
         "unit": "ha", "low": None, "high": None, "status": "supported",
         "evidence": "control_change.csv", "caveat": "West coast, 20 km away"},
        {"id": "projection_reclaimed", "title": "Reclaimed land developed in 2036", "value": 90,
         "unit": "%", "low": 86, "high": 93, "status": "unreliable",
         "evidence": "projection_shares.csv", "caveat": "Backtest missed by 10.3 points"},
        {"id": "projection_all_land", "title": "All land developed in 2036", "value": 93,
         "unit": "%", "low": 91, "high": 95, "status": "supported",
         "evidence": "projection_shares.csv", "caveat": "Extends past trends only"},
        {"id": "vegetation_check", "title": "Vegetation on former sea", "value": 46,
         "unit": "%", "low": None, "high": None, "status": "unreliable",
         "evidence": "change_summary.md", "caveat": "Possibly algae or seagrass on flats"},
        {"id": "h2_cansat", "title": "Drop photos resolve mixed pixels", "value": None,
         "unit": None, "low": None, "high": None, "status": "not measured",
         "evidence": None, "caveat": "No georeferenced drop photos yet"},
        {"id": "accuracy", "title": "Map accuracy from hand labels", "value": None,
         "unit": None, "low": None, "high": None, "status": "not measured",
         "evidence": "accuracy.csv", "caveat": "Validation points not labelled yet"}]

    def write_json(name, data):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")

    write_json("explorer/grid.json", grid)
    write_json("explorer/layers.json", layers)
    write_json("explorer/pixels.json", pixels)
    write_json("explorer/whatif.json", whatif)
    write_json("explorer/findings.json", findings)

    area_rows = []
    for year, m in zip(YEARS, maps):
        seen = (m > 0).sum()
        for value, key in [(1, "water"), (2, "built_up"), (3, "bare_reclaimed"), (4, "vegetation")]:
            ha = (m == value).sum() * RES ** 2 / 10000
            area_rows.append(["study", year, "Landsat", "8 9 10", key, round(ha, 2),
                              round((m == value).sum() / seen, 4), "", "", 3])
    write_csv(folder / "area_timeseries.csv", ["aoi", "year", "sensor", "months", "class",
                                               "area_ha", "fraction", "ci_low", "ci_high",
                                               "n_scenes"], area_rows)
    shares = []
    for area in ["reclaimed land", "all land now"]:
        for year, values in [(2013, (0.17, 0.82, 0.01)), (2026, (0.01, 0.93, 0.05)),
                             (2031, (0.01, 0.91, 0.07)), (2036, (0.02, 0.90, 0.09))]:
            kind = "observed" if year <= 2026 else "projected"
            reliable = "" if kind == "observed" else ("False" if area == "reclaimed land" else "True")
            for name, share in zip(["water", "developed (built-up + bare)", "vegetation"], values):
                low = "" if kind == "observed" else round(share - 0.03, 3)
                high = "" if kind == "observed" else round(share + 0.03, 3)
                shares.append([area, "3 classes", year, name, share, low, high, kind, reliable, 6803])
    write_csv(folder / "projection_shares.csv", ["area", "scheme", "year", "class", "share",
                                                 "ci_low", "ci_high", "kind", "reliable", "pixels"],
              shares)
    summary = []
    for season, epoch, values in [("aug_oct", "before", (30.9, 44.0, 43.6, None)),
                                  ("aug_oct", "after", (33.8, 46.3, 45.1, None)),
                                  ("december", "before", (21.0, 24.1, 23.8, None)),
                                  ("december", "after", (22.0, 25.4, 25.0, None))]:
        for key, value in zip(["water", "built_up", "bare_reclaimed", "vegetation"], values):
            summary.append(["study", season, epoch, key, "" if value is None else value,
                            "" if value is None else value - 1.5, "" if value is None else value + 1.5,
                            "" if value is None else round(value - values[0], 2),
                            24 if epoch == "before" else 49, 0 if value is None else 1000])
    write_csv(folder / "thermal_class_summary.csv",
              ["area", "season", "epoch", "class", "lst_median_c", "ci_low_c", "ci_high_c",
               "relative_heat_c", "n_scenes", "n_pixels"], summary)
    write_csv(folder / "thermal_transitions.csv",
              ["area", "season", "group", "before_lst_c", "after_lst_c", "change_c",
               "change_ci_low_c", "change_ci_high_c", "change_vs_stable_land_c",
               "vs_stable_ci_low_c", "vs_stable_ci_high_c", "n_pixels"],
              [["study", "aug_oct", "water_to_built", 30.9, 45.0, 14.1, 12.4, 16.7, 12.0, 9.4, 13.6, 222],
               ["study", "aug_oct", "water_to_bare", 31.0, 44.6, 13.7, 12.1, 15.6, 11.5, 8.7, 12.8, 1648],
               ["study", "aug_oct", "stable_water", 30.9, 33.8, 2.9, 2.0, 3.6, 0.8, -1.9, 1.6, 9000],
               ["study", "aug_oct", "stable_land", 44.0, 46.1, 2.1, 1.5, 2.8, 0.0, 0.0, 0.0, 5000],
               ["study", "december", "water_to_built", 21.0, 25.3, 4.3, 2.0, 6.0, 3.1, 1.1, 4.6, 222]])

    # Drop or ground test.
    telemetry_header = ["run_id", "time_utc", "t_rel_s", "temp_c", "rh_pct", "pressure_hpa",
                        "height_m", "phase", "lat", "lon"]
    run = "SYNTHETIC-DROP" if drop else "SYNTHETIC-GROUND"
    t = np.arange(0, 240 if drop else 600, 1.0)
    if drop:
        height = np.where(t < 60, 0, np.where(t < 150, (t - 60) * 1.33, 0))
        height = np.where((t >= 150) & (t < 170), 120 - (t - 150) * 6.0, height)
        height = np.where(t >= 170, 0, height)
        phase = np.where(t < 60, "ground", np.where(t < 150, "carry-up",
                         np.where(t < 170, "descent", "landed")))
    else:
        height = np.zeros_like(t)
        phase = np.full(t.shape, "ground")
    temp = 28 + 0.004 * t + 0.1 * np.sin(t / 20)
    tele = [[run, f"2026-12-12T07:{int(x // 60):02d}:{int(x % 60):02d}Z", x, round(c, 2), "",
             round(1017.7 - h / 8.3, 2), round(h, 2), p, "", ""]
            for x, h, c, p in zip(t, height, temp, phase)]
    write_csv(folder / "telemetry.csv", telemetry_header, tele)
    flight = {"synthetic": True, "run_id": run, "kind": "drop" if drop else "ground test",
              "flight_detected": bool(drop), "detection_method": "auto",
              "start_utc": "2026-12-12T07:00:00Z", "end_utc": tele[-1][1],
              "release_utc": "2026-12-12T07:02:30Z" if drop else None,
              "landing_utc": "2026-12-12T07:02:50Z" if drop else None,
              "release_height_m": {"value": 120.0 if drop else None, "uncertainty": 0.3 if drop else None,
                                   "reason": None if drop else "no drop detected"},
              "descent_rate_ms": {"value": 6.0 if drop else None, "uncertainty": 0.1 if drop else None,
                                  "n": 19 if drop else None,
                                  "reason": None if drop else "no drop detected"},
              "packets_received": len(t),
              "packet_delivery": {"value": None, "reason": "no packet counter"}, "notes": []}
    write_json("flight.json", flight)
    write_json("images.json", [])
    write_json("footprints.geojson", {"type": "FeatureCollection", "features": []})
    write_csv(folder / "environment_windows.csv",
              ["period", "quantity", "sensor", "status", "reason", "median", "readings"],
              [["after landing" if drop else "first period", "temp_c", "BMP180", "accepted", "",
                28.4, 60],
               ["after landing" if drop else "first period", "rh_pct", "DHT11", "not measured",
                "no readings in this period", "", 0]])
    write_csv(folder / "thermal_link.csv",
              ["place", "source_of_position", "class", "lst_aug_oct_c", "lst_december_c",
               "relative_heat_c", "thermal_pixels", "cansat_air_c", "power_air_c", "note"],
              [["drop", "none", "", "", "", "", "", "", 26.7,
                "not measured: no georeferenced photo, no GPS fix, tower not confirmed"]])
    # SYNTHETIC wind-drift landing spots around the tower (east, north in metres).
    rng = np.random.default_rng(7)
    spots = [["example 100 m", 100.0, round(e, 1), round(n, 1)]
             for e, n in zip(rng.normal(-60, 70, 300), rng.normal(-140, 60, 300))]
    write_csv(folder / "twin_landing_points.csv", ["option", "height_m", "east_m", "north_m"], spots)
    write_csv(folder / "scorecard.csv",
              ["id", "criterion", "target", "measured", "status", "evidence", "reason"],
              [["S1", "Image acquisition", "2 images/s during descent", "", "not measured", "",
                "no images"],
               ["S3", "Thermal imaging", "at least 5 valid frames", "", "not measured", "",
                "no thermal camera flies"],
               ["S4", "Environmental monitoring", "1 reading/s", "1.01 readings/s", "met", "", ""],
               ["S7", "Multispectral analysis", "2 historical datasets", "Landsat and Sentinel-2",
                "met", "", ""]])
    write_json("control.geojson", {"type": "FeatureCollection", "features": []})
    write_json("manifest.json", {"schema_version": 3, "synthetic": True,
                                 "built_at": "2026-12-08T00:00:00Z", "git_commit": "synthetic",
                                 "data_kind": "synthetic", "run_id": run, "files": []})
    return folder


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python tests/make_explorer_fixture.py <folder> [--drop]")
    print(make_fixture(sys.argv[1], drop="--drop" in sys.argv))
