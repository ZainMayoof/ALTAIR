"""Every dashboard page, with a full SYNTHETIC export, nothing, and a file missing."""

import json
import sys

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from conftest import ROOT  # noqa: E402
from make_dashboard_fixture import make_fixture  # noqa: E402

PAGES = ["views/summary.py", "views/reclamation.py", "views/drop.py", "views/compare.py",
         "views/descent.py"]


def run(monkeypatch, folder, page, team=False):
    monkeypatch.setattr(sys, "argv", ["app.py", "--data", str(folder)])
    monkeypatch.syspath_prepend(str(ROOT / "dashboard"))
    app = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    if team:
        app.session_state["team"] = True
    app.run()
    if page != PAGES[0]:
        app.switch_page(page).run()
    assert not app.exception, app.exception
    return app


def text(app):
    return " ".join(str(e.value) for kind in (app.markdown, app.error, app.title, app.success, app.info, app.header, app.subheader, app.warning, app.get('html'), app.caption) for e in kind)


@pytest.mark.parametrize("page", PAGES)
def test_full_synthetic_export(monkeypatch, tmp_path, page):
    app = run(monkeypatch, make_fixture(tmp_path / "full"), page)
    assert "SYNTHETIC DATA" in text(app)
    assert "Not produced yet" not in text(app)


@pytest.mark.parametrize("page", PAGES)
def test_empty_folder(monkeypatch, tmp_path, page):
    app = run(monkeypatch, tmp_path, page)
    assert "No results yet" in text(app)


@pytest.mark.parametrize("page,missing", [
    (PAGES[0], "change_matrix.csv"), (PAGES[1], "area_timeseries.csv"),
    (PAGES[2], "flight.json"), (PAGES[3], "scales/index.json"),
    (PAGES[4], "twin_flight.csv"), (PAGES[4], "twin_state.json")])
def test_one_file_missing(monkeypatch, tmp_path, page, missing):
    folder = make_fixture(tmp_path / "part")
    (folder / missing).unlink()
    run(monkeypatch, folder, page)


def test_chart_times_are_readable(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "times")
    monkeypatch.setattr(sys, "argv", ["app.py", "--data", str(folder)])
    monkeypatch.syspath_prepend(str(ROOT / "dashboard"))
    import data
    assert data.telemetry()["clock"].notna().all()


def test_wrong_column_is_named(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "bad")
    (folder / "scorecard.csv").write_text("id,criterion\nS1,x\n")
    assert "scorecard.csv is missing the column" in text(run(monkeypatch, folder, PAGES[0]))


def test_wrong_schema_version(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "old")
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["schema_version"] = "0.1"
    (folder / "manifest.json").write_text(json.dumps(manifest))
    assert "schema version" in text(run(monkeypatch, folder, PAGES[0]))


def test_twin_page_with_supported_fit(monkeypatch, tmp_path):
    page = text(run(monkeypatch, make_fixture(tmp_path / "fit", "fit"), PAGES[4]))
    assert "model fits this flight" in page and "model not supported" not in page
    assert "Fit supported" in page


def test_twin_page_never_shows_unsupported_fit(monkeypatch, tmp_path):
    app = run(monkeypatch, make_fixture(tmp_path / "short", "short"), PAGES[4])
    assert "model not supported" in text(app)
    assert "model fits this flight" not in text(app)


def test_twin_page_without_a_run(monkeypatch, tmp_path):
    page = text(run(monkeypatch, make_fixture(tmp_path / "none", None), PAGES[4]))
    assert "Not produced yet" in page


def test_drop_page_shows_the_composite(monkeypatch, tmp_path):
    page = text(run(monkeypatch, make_fixture(tmp_path / "mosaic"), PAGES[2]))
    assert "colours were not averaged" in page


def test_add_data_page_opens_before_any_results_exist(monkeypatch, tmp_path):
    app = run(monkeypatch, tmp_path, "views/upload.py", team=True)
    page = text(app)
    assert "Add a flight" in page and "pipeline has not been run" not in page


def test_add_data_page_with_results(monkeypatch, tmp_path):
    app = run(monkeypatch, make_fixture(tmp_path / "full", None), "views/upload.py", team=True)
    assert "Add a flight" in text(app)


def test_compare_page_shows_agreement_warning_and_gap(monkeypatch, tmp_path):
    app = run(monkeypatch, make_fixture(tmp_path / "cmp", None), "views/compare.py")
    page = text(app)
    assert "agreement may be inflated" in page
    assert "41 to 121 days" in page and "too few satellite pixels to compare" in page.lower()
    assert "does not measure change" in page
    assert "shift-sensitive" in page


def test_reclamation_page_shows_shallow_water_section(monkeypatch, tmp_path):
    app = run(monkeypatch, make_fixture(tmp_path / "rec", None), "views/reclamation.py")
    page = text(app)
    assert "no tide table" in page
