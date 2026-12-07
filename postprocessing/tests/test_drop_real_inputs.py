"""The drop page with what real sensor CSVs and photos can be missing: humidity, signal, photo times."""

import json
import shutil
import sys

import pandas as pd
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from conftest import ROOT  # noqa: E402
from make_dashboard_fixture import make_fixture  # noqa: E402


def drop_page(monkeypatch, folder):
    monkeypatch.setattr(sys, "argv", ["app.py", "--data", str(folder)])
    monkeypatch.syspath_prepend(str(ROOT / "dashboard"))
    app = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60).run()
    app.switch_page("views/drop.py").run()
    assert not app.exception, app.exception
    return app


def test_empty_humidity_and_signal_columns(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "a")
    table = pd.read_csv(folder / "telemetry.csv")
    for column in ("rh_pct", "rssi", "snr"):
        if column in table:
            table[column] = float("nan")
    table.to_csv(folder / "telemetry.csv", index=False)
    drop_page(monkeypatch, folder)


def test_photos_without_capture_time(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "b")
    photos = json.loads((folder / "images.json").read_text())
    for photo in photos:
        photo["time_utc"], photo["height_m"] = None, None
    (folder / "images.json").write_text(json.dumps(photos))
    drop_page(monkeypatch, folder)


def test_no_photos_at_all(monkeypatch, tmp_path):
    folder = make_fixture(tmp_path / "c")
    (folder / "images.json").write_text("[]")
    drop_page(monkeypatch, folder)
