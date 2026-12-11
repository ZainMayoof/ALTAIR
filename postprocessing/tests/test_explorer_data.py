"""Map explorer files from SYNTHETIC maps and tables (src/altair_post/contracts.py)."""

import base64
import json

import numpy as np
import pandas as pd
import pytest

from altair_post import contracts as C
from altair_post.explorer_data import (NOT_MEASURED_I16, centi, transitions_map,
                                       write_explorer)
from altair_post.export import Builder, validate_explorer
from altair_post.satellite.classify import BARE, BUILT, VEGETATION, WATER
from altair_post.satellite.grid import make_grid


def decode(text, dtype, shape):
    return np.frombuffer(base64.b64decode(text), dtype=dtype).reshape(shape)


def synthetic_outputs(config, gate_passed=True, verdict=True):
    """SYNTHETIC: maps and tables shaped like the real pipeline outputs."""
    grid = make_grid(config, "landsat")
    shape = (grid.height, grid.width)
    maps, tables = config["paths"]["maps"], config["paths"]["tables"] / "satellite"
    maps.mkdir(parents=True)
    tables.mkdir(parents=True)
    before = np.full(shape, WATER, np.uint8)
    before[:, : shape[1] // 2] = BUILT
    after = before.copy()
    after[:10, shape[1] // 2:] = BARE          # sea became land
    after[10:12, shape[1] // 2:] = VEGETATION
    for key, classes in [("before", before), ("after", after)]:
        np.savez_compressed(maps / f"classes_forest_{key}.npz", classes=classes)
        composite = np.full((6, *shape), 0.1, np.float32)
        np.savez_compressed(maps / f"composite_{key}.npz", composite=composite,
                            occurrence=(classes == WATER) * 1.0)
        for season in ("aug_oct", "december"):
            lst = np.where(classes == WATER, 31.0, 45.0).astype(np.float32)
            lst[0, 0] = np.nan
            np.savez_compressed(maps / f"thermal_{season}_{key}.npz", lst_c=lst,
                                relative_c=lst - 31, scene_ids=np.array(["a", "b", "c"]))
    years = np.array([2020, 2021])
    np.savez_compressed(maps / "projection_yearly_classes.npz", years=years,
                        scenes=np.array([5, 1]), classes=np.stack([before, after]),
                        reclaimed=(before == WATER) & (after != WATER))
    if gate_passed:
        delta = np.full(shape, np.nan, np.float32)
        delta[after == BARE] = -2.5
        np.savez_compressed(maps / "twin_coast_whatif.npz", status=np.array("ok"),
                            model=np.array("forest"), cv_r2=np.array(0.7),
                            cv_rmse_k=np.array(1.6), gate=np.array(0.5),
                            targets=np.array(["vegetation"]), delta_vegetation=delta)
    else:
        np.savez_compressed(maps / "twin_coast_whatif.npz",
                            status=np.array("not run: model cross-validated R² 0.40 is below 0.5"),
                            model=np.array("linear"), cv_r2=np.array(0.4),
                            cv_rmse_k=np.array(2.3), gate=np.array(0.5), targets=np.array([]))
    summary = {"epochs": {"before": [1997, 2001], "after": [2022, 2026]},
               "primary_method": "forest", "scene_dates": {"before": ["d"] * 3, "after": ["d"] * 3},
               "verdicts": {"forest": {
                   "water": {"change_points": -20.0, "error_limit_points": 4.0,
                             "beyond_error": verdict, "basis": "map areas"},
                   "built-up + bare/reclaimed": {"change_points": 18.0, "error_limit_points": 5.0,
                                                 "beyond_error": verdict, "basis": "map areas"}}}}
    (tables / "change_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    pd.DataFrame([{"method": "forest", "class": n, "change_ha": v, "bootstrap_low_ha": v - 10,
                   "bootstrap_high_ha": v + 10}
                  for n, v in [("water", -600.0), ("built-up + bare/reclaimed", 500.0)]]
                 ).to_csv(tables / "area_change.csv", index=False)
    pd.DataFrame([{"area": "study", "season": s, "group": "water_to_bare", "before_lst_c": 31,
                   "after_lst_c": 45, "change_vs_stable_land_c": 12.0, "vs_stable_ci_low_c": 9.0,
                   "vs_stable_ci_high_c": 14.0, "n_pixels": 100, "n_scenes_before": 20,
                   "n_scenes_after": 40} for s in ("aug_oct", "december")]
                 ).to_csv(tables / "thermal_transitions.csv", index=False)
    return grid


def export(config, tmp_path, run_id=None):
    out = Builder(tmp_path / "dash")
    out.folder.mkdir()
    write_explorer(out, config, [], run_id)
    return out


def test_files_layers_and_findings_follow_the_contract(config, tmp_path):
    grid = synthetic_outputs(config)
    out = export(config, tmp_path)
    folder = out.folder
    validate_explorer(folder)  # raises if the contract is broken
    layers = json.loads((folder / "explorer/layers.json").read_text(encoding="utf-8"))
    ids = {layer["id"] for layer in layers}
    assert {"classes_before", "classes_after", "change", "reclaimed", "heat_aug_oct_after",
            "relative_december_before", "heat_change_aug_oct", "classes_2020"} <= ids
    one_scene = next(layer for layer in layers if layer["id"] == "classes_2021")
    assert one_scene["reliable"] is False and one_scene["caveat"]
    grid_json = json.loads((folder / "explorer/grid.json").read_text(encoding="utf-8"))
    assert (grid_json["width"], grid_json["height"]) == (grid.width, grid.height)
    findings = {f["id"]: f for f in
                json.loads((folder / "explorer/findings.json").read_text(encoding="utf-8"))}
    assert set(C.FINDING_IDS) <= set(findings)
    assert findings["h1_water"]["status"] == "supported"
    assert findings["h1_water"]["value"] == pytest.approx(-600)
    assert findings["heat_reclaimed"]["value"] == pytest.approx(12)
    # results that do not exist are null with a reason, never zero
    for key in ("h2_cansat", "accuracy", "projection_reclaimed", "control_noise"):
        assert findings[key]["status"] == "not measured"
        assert findings[key]["value"] is None and findings[key]["caveat"]


def test_h1_not_supported_when_within_error(config, tmp_path):
    synthetic_outputs(config, verdict=False)
    findings = json.loads((export(config, tmp_path).folder / "explorer/findings.json")
                          .read_text(encoding="utf-8"))
    assert {f["id"]: f["status"] for f in findings}["h1_developed"] == "not supported"


def test_pixels_decode_to_the_maps(config, tmp_path):
    grid = synthetic_outputs(config)
    folder = export(config, tmp_path).folder
    pixels = json.loads((folder / "explorer/pixels.json").read_text(encoding="utf-8"))
    shape = (grid.height, grid.width)
    classes = decode(pixels["classes_u8"], np.uint8, (2, *shape))
    assert classes[1, 0, -1] == BARE and classes[0, 0, -1] == WATER
    lst = decode(pixels["lst_cK_i16"]["aug_oct_after"], "<i2", shape)
    assert lst[0, 0] == NOT_MEASURED_I16 and lst[0, -1] == 4500
    transition = decode(pixels["transition_u8"], np.uint8, shape)
    assert transition[0, -1] == 4 and transition[11, -1] == 5 and transition[-1, 0] == 2
    assert decode(pixels["reclaimed_u8"], np.uint8, shape)[0, -1] == 1


def test_whatif_ok_and_refused(config, tmp_path):
    grid = synthetic_outputs(config)
    whatif = json.loads((export(config, tmp_path).folder / "explorer/whatif.json")
                        .read_text(encoding="utf-8"))
    assert whatif["status"] == "ok" and whatif["targets"] == ["vegetation"]
    delta = decode(whatif["delta_cK_i16"]["vegetation"], "<i2", (grid.height, grid.width))
    assert delta[0, -1] == -250 and delta[-1, 0] == NOT_MEASURED_I16


def test_whatif_not_run_below_gate(config, tmp_path):
    synthetic_outputs(config, gate_passed=False)
    whatif = json.loads((export(config, tmp_path).folder / "explorer/whatif.json")
                        .read_text(encoding="utf-8"))
    assert whatif["status"].startswith("not run") and whatif["delta_cK_i16"] == {}


def test_nothing_on_disk_writes_no_explorer_files(config, tmp_path):
    folder = export(config, tmp_path).folder
    assert not (folder / "explorer").exists()


def test_helpers():
    assert centi(np.array([1.234, np.nan])).tolist() == [123, NOT_MEASURED_I16]
    before = np.array([[WATER, BUILT]])
    after = np.array([[BUILT, WATER]])
    assert transitions_map(before, after).tolist() == [[3, 6]]


def test_validation_catches_a_bad_finding(config, tmp_path):
    synthetic_outputs(config)
    folder = export(config, tmp_path).folder
    path = folder / "explorer/findings.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["status"] = "probably"
    path.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(ValueError):
        validate_explorer(folder)


def test_dashboard_fixture_includes_valid_explorer_files(tmp_path):
    from make_dashboard_fixture import make_fixture

    folder = make_fixture(tmp_path / "fixture")  # make_fixture runs validate()
    assert (folder / "explorer/pixels.json").exists()
    assert json.loads((folder / "manifest.json").read_text(encoding="utf-8"))[
        "schema_version"] == C.SCHEMA_VERSION


def test_explore_server_routes_and_refuses_escapes(tmp_path):
    from altair_post.explore import resolve

    app, data = tmp_path / "app", tmp_path / "data"
    assert resolve("/index.html", app, data) == (app / "index.html").resolve()
    assert resolve("/data/explorer/grid.json?x=1", app, data) == \
        (data / "explorer/grid.json").resolve()
    assert resolve("/outputs/dashboard/a%20b.csv", app, data) == (data / "a b.csv").resolve()
    escaped = resolve("/data/../../secret.txt", app, data)
    assert escaped.name == "__outside__"


def test_h2_with_mixed_pixels_stays_not_measured_without_a_value(config):
    """SYNTHETIC purity table: mixing under the photos is not yet proof that Sentinel-2 misses it."""
    import pandas as pd
    from altair_post import explorer_data
    folder = config["paths"]["tables"] / "RUN-1"
    folder.mkdir(parents=True)
    pd.DataFrame({"pixels": [10, 30], "share_mixed": [0.5, 0.2]}).to_csv(
        folder / "purity_summary_sentinel2.csv", index=False)
    found = explorer_data.h2_finding(config, "RUN-1")
    assert found["status"] == "not measured" and found["value"] is None
    assert "28%" in found["caveat"]


def test_informs_only_on_measured_findings():
    from altair_post.explorer_data import with_informs
    measured = with_informs({"id": "heat_reclaimed", "status": "supported"})
    missing = with_informs({"id": "heat_reclaimed", "status": "not measured"})
    assert "surface materials" in measured["informs"] and missing["informs"] is None
    assert with_informs({"id": "accuracy", "status": "measured"})["informs"] is None


def test_priority_map_marks_thirds_of_reclaimed_land_only():
    """SYNTHETIC: 9 reclaimed pixels with heat 1 to 9, one non-reclaimed hot pixel."""
    import numpy as np
    from altair_post.explorer_data import priority_map
    relative = np.array([[1, 2, 3, 4, 5, 6, 7, 8, 9, 50]], float)
    reclaimed = np.array([[1] * 9 + [0]], np.uint8)
    found, details = priority_map(reclaimed, relative)
    assert found[0, 9] == 0                                      # not reclaimed: never marked
    assert (found[0, 6:9] == 1).all() and (found[0, 0:3] == 2).all()
    assert details["pixels_look_here_first"] == 3 and details["pixels_benchmark"] == 3
    assert details["pixels_neither"] == 3
    assert priority_map(reclaimed[:, :2], relative)[0] is None


# ---------------------------------------------------------------- spectral index maps (SYNTHETIC)

class FakeLayers:
    def __init__(self):
        self.added = []

    def add(self, layer_id, *args, **kwargs):
        self.added.append((layer_id, kwargs))


def test_index_layers_blank_ndbi_over_dark_water_and_give_class_medians():
    import numpy as np
    from altair_post import explorer_data

    # 1 x 2 grid: a water pixel (dark in NIR and SWIR1) and a land pixel
    composite = np.array([[[0.02, 0.10]], [[0.06, 0.15]], [[0.02, 0.18]],
                          [[0.002, 0.25]], [[0.02, 0.30]], [[0.02, 0.25]]], np.float32)
    maps = {"composite_after": composite, "classes_after": np.array([[1, 2]], np.uint8)}
    config = {"index_maps": {"ndbi": [-0.5, 0.5, "PuOr_r"], "ndvi": [-0.4, 0.6, "BrBG"]},
              "index_ndbi_min_nir_swir1": 0.08, "analysis": {"vari_min_denominator": 0.01}}
    layers = FakeLayers()
    explorer_data.index_layers(layers, config, {"scene_dates": {"after": ["d"]}}, maps, {"after": "x"})
    assert np.isnan(maps["index_ndbi_after"][0, 0])               # water: blank, not "built-up"
    assert maps["index_ndbi_after"][0, 1] == pytest.approx((0.30 - 0.25) / 0.55, rel=1e-4)
    assert maps["index_ndvi_after"][0, 0] < 0                     # NDVI still negative over water
    ndbi = next(kw for name, kw in layers.added if name == "index_ndbi_after")
    assert ndbi["extra"]["median_by_class"]["water"] is None
    assert ndbi["extra"]["index"] == "ndbi"


def test_index_by_third_uses_hottest_and_coolest_reclaimed_pixels():
    import numpy as np
    from altair_post import explorer_data

    found = np.array([[1, 1, 2, 0]], np.uint8)
    maps = {"index_ndvi_after": np.array([[0.1, 0.3, 0.6, 0.9]])}
    table = explorer_data.index_by_third(found, maps)
    assert table["ndvi"] == {"hottest": pytest.approx(0.2), "coolest": pytest.approx(0.6)}
