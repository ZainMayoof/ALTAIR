"""The static explorer app (explorer/): SYNTHETIC fixture and offline checks.

The fixture made by tests/make_explorer_fixture.py is synthetic test data.
These tests check that it follows src/altair_post/contracts.py (so the app is tested
against the same shapes the real export writes) and that the app itself only
loads files that ship with it: no web addresses, so it works offline.
"""

import base64
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "explorer"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_explorer_fixture import make_fixture  # noqa: E402

CLASS_LST_KEYS = {"aug_oct_before", "aug_oct_after", "december_before", "december_after"}
FINDING_KEYS = {"id", "title", "value", "unit", "low", "high", "status", "evidence", "caveat"}
STATUSES = {"supported", "not supported", "unreliable", "not measured"}
LAYER_KEYS = {"id", "mode", "group", "title", "year", "epoch", "season", "png",
              "bounds_lonlat", "legend", "source", "caveat", "reliable"}


def byte_count(text):
    return len(base64.b64decode(text))


@pytest.fixture(params=[False, True], ids=["ground", "drop"])
def fixture(tmp_path, request):
    make_fixture(tmp_path, drop=request.param)
    return tmp_path


def load(folder, name):
    return json.loads((folder / "explorer" / name).read_text(encoding="utf-8"))


def test_grid_and_layers_follow_contract(fixture):
    grid = load(fixture, "grid.json")
    for key in ("crs", "resolution_m", "width", "height", "bounds_utm", "bounds_lonlat", "epochs"):
        assert key in grid
    layers = load(fixture, "layers.json")
    assert layers, "no layers"
    for layer in layers:
        assert LAYER_KEYS <= set(layer), layer["id"]
        assert (fixture / layer["png"]).is_file(), layer["png"]  # relative to the data folder
    modes = {layer["mode"] for layer in layers}
    assert {"then_now", "heat"} <= modes


def test_pixel_arrays_have_the_right_length(fixture):
    grid = load(fixture, "grid.json")
    pixels = load(fixture, "pixels.json")
    cells = grid["width"] * grid["height"]
    assert byte_count(pixels["classes_u8"]) == len(pixels["years"]) * cells
    assert set(pixels["lst_cK_i16"]) == CLASS_LST_KEYS
    for text in pixels["lst_cK_i16"].values():
        assert byte_count(text) == 2 * cells
    assert byte_count(pixels["transition_u8"]) == cells
    assert byte_count(pixels["reclaimed_u8"]) == cells


def test_whatif_and_findings_follow_contract(fixture):
    grid = load(fixture, "grid.json")
    whatif = load(fixture, "whatif.json")
    assert whatif["status"] == "ok" or whatif["status"].startswith("not")
    for target in whatif["targets"]:
        assert byte_count(whatif["delta_cK_i16"][target]) == 2 * grid["width"] * grid["height"]
    findings = load(fixture, "findings.json")
    for finding in findings:
        assert FINDING_KEYS <= set(finding)
        assert finding["status"] in STATUSES


def test_fixture_is_labelled_synthetic(fixture):
    assert load(fixture, "grid.json").get("synthetic") is True


def app_files():
    return [APP / "index.html", APP / "style.css", *sorted((APP / "js").glob("*.js"))]


def test_app_uses_no_web_addresses():
    for path in app_files():
        text = path.read_text(encoding="utf-8")
        # The SVG namespace string is a name, not something that is downloaded.
        text = text.replace("http://www.w3.org/2000/svg", "")
        assert not re.search(r"https?://|//cdn|@import", text), path.name


def test_app_references_only_files_that_exist():
    html = (APP / "index.html").read_text(encoding="utf-8")
    for ref in re.findall(r'(?:src|href)="([^"#]+)"', html):
        assert (APP / ref).is_file(), ref
    for path in (APP / "js").glob("*.js"):
        for ref in re.findall(r'from\s+"(\./[^"]+)"', path.read_text(encoding="utf-8")):
            assert (path.parent / ref).is_file(), f"{path.name} imports {ref}"
    css = (APP / "style.css").read_text(encoding="utf-8")
    for ref in re.findall(r'url\("([^"]+)"\)', css):
        assert (APP / ref).is_file(), ref
