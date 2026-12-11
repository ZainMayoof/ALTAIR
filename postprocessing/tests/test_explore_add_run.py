"""Adding drop files from the explorer page: the local server's /api/check and /api/add-run.

All files here are SYNTHETIC. The analysis step is replaced by a stand-in so the test is fast.
"""

import base64
import functools
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import cv2
import numpy as np
import pytest

from altair_post import explore, intake

TELEMETRY = "time,temperature,humidity,pressure,altitude\n2026-12-10T08:00:00Z,28.0,,1013.2,3\n" \
            "2026-12-10T08:00:01Z,28.1,,1013.1,4\n"


def jpeg():
    ok, data = cv2.imencode(".jpg", np.full((40, 60, 3), 120, np.uint8))
    return data.tobytes()


@pytest.fixture
def server(config, tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "process_run", lambda run_id, cfg: (True, "analysed (stand-in)"))
    handler = functools.partial(explore.Handler, app=tmp_path, data=tmp_path, config=config)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def post(port, route, body, origin=None):
    connection = http.client.HTTPConnection("127.0.0.1", port)
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    connection.request("POST", route, json.dumps(body), headers)
    response = connection.getresponse()
    data = response.read()
    return response.status, (json.loads(data) if response.status == 200 else None)


def files(*items):
    return [{"name": name, "data": base64.b64encode(data).decode()} for name, data in items]


def test_check_describes_files_and_saves_nothing(server, config):
    status, answer = post(server, "/api/check", {"run_id": "DROP-A", "files": files(
        ("telemetry.csv", TELEMETRY.encode()), ("IMG_1.jpg", jpeg()), ("notes.docx", b"x"))})
    assert status == 200 and answer["ok"], answer
    kinds = {f["name"]: f["kind"] for f in answer["files"]}
    assert kinds == {"telemetry.csv": "telemetry", "IMG_1.jpg": "image", "notes.docx": None}
    assert not (config["paths"]["runs"] / "DROP-A").exists()


def test_check_needs_telemetry(server):
    _, answer = post(server, "/api/check", {"run_id": "DROP-B", "files": files(("IMG_1.jpg", jpeg()))})
    assert not answer["ok"] and any("needs telemetry" in p for p in answer["problems"])


def test_add_run_saves_then_analyses_and_never_overwrites(server, config):
    body = {"run_id": "DROP-C", "files": files(("telemetry.csv", TELEMETRY.encode()), ("IMG_1.jpg", jpeg()))}
    _, answer = post(server, "/api/add-run", body)
    folder = config["paths"]["runs"] / "DROP-C"
    assert answer["ok"] and answer["saved"] and (folder / "images" / "IMG_1.jpg").exists()
    _, again = post(server, "/api/add-run", body)
    assert not again["ok"] and any("already exists" in p for p in again["problems"])


def test_other_web_sites_cannot_post(server, config):
    status, _ = post(server, "/api/add-run", {"run_id": "DROP-D", "files": files(
        ("telemetry.csv", TELEMETRY.encode()))}, origin="https://example.com")
    assert status == 403
    assert not (config["paths"]["runs"] / "DROP-D").exists()
