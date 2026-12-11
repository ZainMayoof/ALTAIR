"""Files added with add-run become a new run folder, never an overwritten one."""

import json
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pytest

from altair_post import intake
from altair_post.config import load_config
from altair_post.pipeline import run_pipeline
from synthetic import synthetic_dynamic_drop

TELEMETRY = "time,temperature,humidity,pressure,altitude\n2026-12-10T08:00:00Z,28.0,,1013.2,3\n" \
            "2026-12-10T08:00:01Z,28.1,,1013.1,4\n"


def png(value=120):
    ok, data = cv2.imencode(".jpg", np.full((40, 60, 3), value, np.uint8))
    return data.tobytes()


def test_run_id_rules(config):
    assert intake.check_run_id("DROP-20261210T080000Z", config) is None
    for bad in ["", "..", "a/b", "a b", "-start", "x" * 65, "run:1", "run\\1"]:
        assert intake.check_run_id(bad, config)


def test_existing_run_is_never_overwritten(config):
    folder = config["paths"]["runs"] / "KEEP"
    folder.mkdir()
    (folder / "telemetry.csv").write_text("original", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        intake.save_run("KEEP", [("telemetry", "telemetry.csv", TELEMETRY.encode())], config)
    assert (folder / "telemetry.csv").read_text(encoding="utf-8") == "original"


def test_files_are_saved_under_the_names_the_pipeline_reads(config):
    uploads = [("telemetry", "export (1).csv", TELEMETRY.encode()),
               ("flight_log", "my log.yaml", b"release_height_m: 100\n"),
               ("session", "s.json", json.dumps({"session": {"imageCount": 1}}).encode()),
               ("image", "IMG_1.jpg", png()), ("image", "IMG_2.jpg", png(200))]
    folder = intake.save_run("NEW-1", uploads, config)
    assert (folder / "telemetry.csv").exists() and (folder / "flight_log.yaml").exists()
    assert (folder / "session.json").exists()
    assert sorted(p.name for p in (folder / "images").iterdir()) == ["IMG_1.jpg", "IMG_2.jpg"]


def test_an_upload_cannot_write_outside_its_run_folder(config):
    folder = intake.save_run("NEW-2", [("telemetry", "telemetry.csv", TELEMETRY.encode()),
                                       ("image", "../../evil.jpg", png()),
                                       ("image", "..\\..\\evil2.jpg", png())], config)
    assert sorted(p.name for p in (folder / "images").iterdir()) == ["evil.jpg", "evil2.jpg"]
    assert not (config["paths"]["runs"].parent / "evil.jpg").exists()


def test_bad_files_are_described_not_raised(config):
    wrong = intake.inspect_upload("telemetry", "t.csv", b"a,b\n1,2\n", config)
    assert not wrong["ok"] and "missing columns" in wrong["problems"][0]
    assert not intake.inspect_upload("image", "x.jpg", b"not a picture", config)["ok"]
    assert not intake.inspect_upload("image", "x.gif", png(), config)["ok"]
    assert not intake.inspect_upload("flight_log", "f.yaml", b"- a\n- b\n", config)["ok"]
    assert not intake.inspect_upload("session", "s.json", b"{}", config)["ok"]
    assert not intake.inspect_upload("telemetry", "t.csv", b"", config)["ok"]
    assert not intake.inspect_upload("serial", "s.txt", b"hello\nworld\n", config)["ok"]
    good = intake.inspect_upload("telemetry", "t.csv", TELEMETRY.encode(), config)
    assert good["ok"] and "2 rows" in good["summary"] and "2026-12-10" in good["summary"]


def test_limits(config):
    config["intake"]["max_file_mb"] = 0.00001
    assert "larger than" in intake.inspect_upload("telemetry", "t.csv", TELEMETRY.encode(), config)["problems"][0]
    config["intake"]["max_file_mb"] = 50
    config["intake"]["max_images"] = 1
    with pytest.raises(ValueError, match="more than the limit"):
        intake.save_run("NEW-3", [("telemetry", "t.csv", TELEMETRY.encode()),
                                  ("image", "a.jpg", png()), ("image", "b.jpg", png())], config)
    assert not (config["paths"]["runs"] / "NEW-3").exists()


def test_a_failed_save_leaves_no_half_written_run(config):
    with pytest.raises(ValueError):
        intake.save_run("NEW-4", [("telemetry", "t.csv", TELEMETRY.encode()),
                                  ("telemetry", "t2.csv", TELEMETRY.encode())], config)
    with pytest.raises(ValueError, match="both called"):
        intake.save_run("NEW-5", [("telemetry", "t.csv", TELEMETRY.encode()),
                                  ("image", "a/IMG.jpg", png()), ("image", "b/IMG.jpg", png())], config)
    assert not (config["paths"]["runs"] / "NEW-4").exists()
    assert not (config["paths"]["runs"] / "NEW-5").exists()


def test_sd_log_and_serial_lines_are_accepted(config):
    sd = "time_ms,pressure_hPa,temp_C\n0,1013.2,28\n1000,1013.1,28.1\n"
    assert intake.inspect_upload("sd_log", "sd.csv", sd.encode(), config)["ok"]
    line = "28.0,1013.2,3.0,0.1,0.2,0.3,0.0,0.0,1.0,0,0,50,4.9,9\n"
    assert intake.inspect_upload("serial", "serial.txt", line.encode(), config)["ok"]


def test_dropped_files_run_through_the_whole_pipeline(config):
    table, _ = synthetic_dynamic_drop(release_height_m=120.0, terminal_speed_ms=6.0)
    folder = intake.save_run("UPLOAD-SYNTHETIC", [("telemetry", "t.csv", table.to_csv(index=False).encode())], config)
    assert (folder / "telemetry.csv").exists()
    ok, log = intake.process_run("UPLOAD-SYNTHETIC", config)
    assert ok, log
    assert (config["paths"]["dashboard"] / "twin_state.json").exists()
    assert (config["paths"]["dashboard"] / "flight.json").exists()
    flight = json.loads((config["paths"]["dashboard"] / "flight.json").read_text(encoding="utf-8"))
    assert flight["flight_detected"] and flight["run_id"] == "UPLOAD-SYNTHETIC"


def test_a_run_that_cannot_be_analysed_is_reported(config):
    ok, log = intake.process_run("DOES-NOT-EXIST", config)
    assert not ok and "error" in log


MC_ZIP = __import__("pathlib").Path(__file__).parent / "data" / "altair_mission_control_demo_SYNTHETIC.zip"


def make_zip(files):
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def test_mission_control_zip_is_described_and_saved(config):
    data = MC_ZIP.read_bytes()
    checked = intake.inspect_upload("mission_zip", "altair-1.zip", data, config)
    assert checked["ok"], checked
    assert "files and 0 thumbnails" in checked["summary"]
    folder = intake.save_run("MC-1", [("mission_zip", "altair-1.zip", data)], config)
    names = sorted(p.name for p in folder.iterdir())
    assert {"telemetry.csv", "mission.json", "events.json", "raw_serial.log"} <= set(names)


def test_zip_with_thumbnails_and_nothing_unexpected(config):
    data = make_zip({"telemetry.csv": MC_ZIP and __import__("zipfile").ZipFile(MC_ZIP).read("telemetry.csv"),
                     "thumbnails/1_3.jpg": png(), "../../evil.txt": b"x", "other.exe": b"x"})
    folder = intake.save_run("MC-2", [("mission_zip", "a.zip", data)], config)
    assert sorted(p.name for p in (folder / "thumbnails").iterdir()) == ["1_3.jpg"]
    assert not (config["paths"]["runs"].parent / "evil.txt").exists()
    assert not (folder / "other.exe").exists() and not (folder / "evil.txt").exists()


def test_bad_zips_are_refused(config):
    assert not intake.inspect_upload("mission_zip", "a.zip", b"not a zip", config)["ok"]
    assert not intake.inspect_upload("mission_zip", "a.zip", make_zip({"notes.txt": b"hi"}), config)["ok"]
    big = make_zip({"telemetry.csv": b"x" * 50000})            # compresses to a few hundred bytes
    config["intake"]["max_file_mb"] = 0.001                   # zip itself small, contents too big
    assert "more than" in intake.inspect_upload("mission_zip", "a.zip", big, config)["problems"][0]


def test_zip_and_a_separate_telemetry_csv_cannot_be_mixed(config):
    import pytest
    with pytest.raises(ValueError, match="only one"):
        intake.save_run("MC-3", [("mission_zip", "a.zip", MC_ZIP.read_bytes()),
                                 ("telemetry", "t.csv", TELEMETRY.encode())], config)


def test_zip_run_goes_through_the_whole_pipeline(config):
    intake.save_run("MC-4", [("mission_zip", "a.zip", MC_ZIP.read_bytes())], config)
    ok, log = intake.process_run("MC-4", config)
    assert ok, log


def test_guess_kind_from_name_and_content():
    config = load_config(Path(__file__).parent.parent / "config.yaml")
    assert intake.guess_kind("a.zip", b"", config) == "mission_zip"
    assert intake.guess_kind("IMG_1.JPG", b"", config) == "image"
    assert intake.guess_kind("sd.csv", b"time_ms,packet_no", config) == "sd_log"
    assert intake.guess_kind("telemetry.csv", b"received_at,x", config) == "telemetry"
    assert intake.guess_kind("flight_log.yaml", b"", config) == "flight_log"
    assert intake.guess_kind("notes.docx", b"", config) is None


def test_add_run_command_saves_files_then_analyses(config, tmp_path, monkeypatch):
    """The command-line route into a run folder: python -m altair_post add-run (SYNTHETIC files)."""
    from altair_post import cli
    (tmp_path / "telemetry.csv").write_text(TELEMETRY, encoding="utf-8")
    (tmp_path / "IMG_1.jpg").write_bytes(png())
    (tmp_path / "notes.docx").write_bytes(b"not used")
    analysed = []
    monkeypatch.setattr(intake, "process_run", lambda run_id, cfg: (analysed.append(run_id), (True, "done"))[1])
    cli.add_run("CLI-1", [tmp_path / "telemetry.csv", tmp_path / "IMG_1.jpg", tmp_path / "notes.docx"], config)
    folder = config["paths"]["runs"] / "CLI-1"
    assert (folder / "telemetry.csv").exists() and (folder / "images" / "IMG_1.jpg").exists()
    assert analysed == ["CLI-1"]


def test_add_run_command_refuses_a_run_without_telemetry(config, tmp_path):
    from altair_post import cli
    (tmp_path / "IMG_1.jpg").write_bytes(png())
    with pytest.raises(SystemExit, match="needs telemetry"):
        cli.add_run("CLI-2", [tmp_path / "IMG_1.jpg"], config)
    assert not (config["paths"]["runs"] / "CLI-2").exists()
