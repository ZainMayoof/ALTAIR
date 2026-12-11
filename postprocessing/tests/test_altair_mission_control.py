"""Altair Mission Control export. The sample zip is SYNTHETIC: the app's own demo mode, not a flight."""

import io
import shutil
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from altair_post import ingest, link
from altair_post.pipeline import run_pipeline

SAMPLE = Path(__file__).parent / "data" / "altair_mission_control_demo_SYNTHETIC.zip"


def unpack(config, run_id="MC-DEMO", drop=None):
    folder = config["paths"]["runs"] / run_id
    folder.mkdir(parents=True)
    with zipfile.ZipFile(SAMPLE) as z:
        z.extractall(folder)
    if drop is not None:
        frame = pd.read_csv(folder / "telemetry.csv")
        frame = frame[~frame["sequence"].isin(drop)]
        frame.to_csv(folder / "telemetry.csv", index=False)
    return folder


def test_format_is_detected_and_read(config):
    folder = unpack(config)
    assert ingest.is_altair_export(folder / "telemetry.csv")
    table, info = ingest.load_run("MC-DEMO", config)
    assert info["source"] == "altair_mission_control"
    assert len(table) > 20
    assert table["packet_id"].tolist() == sorted(table["packet_id"])
    assert table["radio_id"].eq(9).all() and table["rssi"].notna().all() and table["snr"].notna().all()
    assert table["rail_5v"].between(4, 5).all()
    assert table["lat"].isna().all()                              # GPS 0, 0 is no fix
    assert info["mission_control"]["baseline_hpa"] is None        # demo never set one


def test_onboard_clock_sets_relative_time(config):
    unpack(config)
    table, _ = ingest.load_run("MC-DEMO", config)
    raw = pd.read_csv(config["paths"]["runs"] / "MC-DEMO" / "telemetry.csv")
    assert np.allclose(table["t_rel_s"], (raw["flight_ms"] - raw["flight_ms"].min()) / 1000)
    assert table["time_utc"].dt.year.eq(2026).all()


def test_packet_delivery_is_exact_with_the_counter(config):
    unpack(config, drop=[3, 4, 10])
    table, info = ingest.load_run("MC-DEMO", config)
    result = link.delivery(table, info, None)
    expected = int(table["packet_id"].max() - table["packet_id"].min() + 1)
    assert result["reason"] is None and result["expected"] == expected
    assert result["received"] == len(table) and expected - len(table) == 3
    assert result["value"] == pytest.approx(len(table) / expected)


def test_a_reset_does_not_count_as_packet_loss(config):
    folder = unpack(config)
    frame = pd.read_csv(folder / "telemetry.csv")
    second = frame.iloc[:10].copy()
    second["boot"] = 2
    second["received_at"] = frame["received_at"].max() + 5 + np.arange(10)
    pd.concat([frame, second]).to_csv(folder / "telemetry.csv", index=False)
    table, info = ingest.load_run("MC-DEMO", config)
    result = link.delivery(table, info, None)
    assert result["value"] == pytest.approx(1.0)
    assert table["t_rel_s"].notna().all() and table["t_rel_s"].is_monotonic_increasing


def test_duplicate_packets_are_dropped(config):
    folder = unpack(config)
    frame = pd.read_csv(folder / "telemetry.csv")
    pd.concat([frame, frame.iloc[:5]]).to_csv(folder / "telemetry.csv", index=False)
    table, _ = ingest.load_run("MC-DEMO", config)
    assert len(table) == len(frame)


def test_hexstar_format_still_reads(config):
    folder = config["paths"]["runs"] / "HEX"
    folder.mkdir(parents=True)
    (folder / "telemetry.csv").write_text(
        "time,temperature,humidity,pressure,altitude\n2026-11-28T08:00:00Z,28.0,,1013.2,3\n"
        "2026-11-28T08:00:01Z,28.1,,1013.1,4\n", encoding="utf-8")
    table, info = ingest.load_run("HEX", config)
    assert info["source"] == "mission_control" and len(table) == 2


def test_whole_pipeline_on_the_demo_export(config):
    unpack(config)
    results, files = run_pipeline("MC-DEMO", config, until="link")
    assert results["info"]["source"] == "altair_mission_control"
    text = (config["paths"]["tables"] / "MC-DEMO" / "link.md").read_text(encoding="utf-8")
    assert "Packet delivery: not measured" not in text and "packets (" in text
    summary = (config["paths"]["tables"] / "MC-DEMO" / "flight_summary.md").read_text(encoding="utf-8")
    assert "Time basis: onboard flight_ms" in summary
