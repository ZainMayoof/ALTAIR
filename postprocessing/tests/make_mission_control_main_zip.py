"""Make tests/data/altair_mission_control_main_demo_SYNTHETIC.zip. SYNTHETIC: nothing is measured.

The ZIP is written by the real Altair Mission Control code on the `main` branch (protocol.py
Parser and store.py Store), fed with serial lines in the firmware v1.2 format. Only the flight
itself is invented: 30 s on the ground, a carry up to 100 m, a fall at 7 m/s, 30 s landed.
Two radio thumbnails are included, so thumbnail timing can be tested.

    git worktree add ../main-wt origin/main
    python tests/make_mission_control_main_zip.py ../main-wt/Altair_Mission_Control

app.py is not imported (it needs FastAPI). The few lines of its Station.ingest that count
packets per boot are copied below, so the export has the same session_received and
session_missing columns as one made by the app.
"""

import math
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).parent / "data" / "altair_mission_control_main_demo_SYNTHETIC.zip"
TEAM = 2                 # TEAM_ID in Protocol.h on main
PERIOD_S = 1.2           # TELEMETRY_MS in Protocol.h on main
START = 1796879400.0     # 2026-12-10 05:10 UTC, the laptop clock of the fake session


def height_at(t):
    """SYNTHETIC height above ground (m) at time t (s)."""
    if t < 30:
        return 0.0
    if t < 90:
        return 100.0 * (t - 30) / 60
    if t < 110:
        return 100.0
    return max(0.0, 100.0 - 7.0 * (t - 110))


def tiny_jpeg(shade):
    """A SYNTHETIC 32 x 24 preview, small enough for the 1200 byte radio limit."""
    picture = np.full((24, 32, 3), shade, np.uint8)
    picture[8:16, 10:22] = 255 - shade
    ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 30])
    assert ok and len(data) <= 1200
    return data.tobytes()


def lines_for(i, t, images_saved):
    h = height_at(t)
    pressure = 1013.25 * (1 - h / 44330) ** (1 / 0.1903) + 2.0
    sensors = (f"{28 + 0.2 * math.sin(t / 9):.2f},{pressure:.2f},{h:.2f},1,0,-1,0.02,0.01,0.98,"
               f"0.000000,0.000000,55.0,4.90,{TEAM}")
    meta = f"M,1,{i},{2 * i},{int(t * 1000)},47,{i + 1},0,0,0,0"
    camera = f"C,1,{images_saved},0,0,{400},0,0"
    return [sensors, meta, camera, f"R,{-70 + int(3 * math.sin(t / 3))},{9.0 + math.sin(t):.1f}"]


def chunk_lines(boot, image, data):
    return [f"I,{boot},{image},{off},{len(data)},{data[off:off + 64].hex()}"
            for off in range(0, len(data), 64)]


def main(mission_control):
    sys.path.insert(0, str(Path(mission_control).resolve()))
    from protocol import Parser
    from store import Store

    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder) / "missions.sqlite3"))
        session = store.create("SYNTHETIC main-branch demo", "demo")
        parser, counts = Parser(TEAM), {}
        thumbnails = {112.0: (1, 60), 116.0: (2, 160)}   # time of capture: (image, shade)
        images_saved, t, i = 0, 0.0, 0
        while t < 160:
            for start, (image, _) in thumbnails.items():
                if t >= start:
                    images_saved = max(images_saved, image)
            lines = lines_for(i, t, images_saved)
            for start, (image, shade) in thumbnails.items():
                if start <= t < start + PERIOD_S:
                    lines += chunk_lines(1, image, tiny_jpeg(shade))
            for line in lines:
                now = START + t
                store.raw(session, line, now)
                result = parser.feed(line, now)
                if not result:
                    continue
                kind, p = result
                if kind == "chunk":
                    store.chunk(session, p)
                elif kind == "packet":
                    # copied from Station.ingest in app.py on main
                    prior = counts.get(p["boot"])
                    if prior is None:
                        counts[p["boot"]] = [p["sequence"], 0, 1]
                    else:
                        delta = (p["sequence"] - prior[0]) & 0xffffffff
                        if delta == 0 or delta >= 2 ** 31:
                            continue
                        prior[0] = p["sequence"]
                        prior[1] += delta - 1
                        prior[2] += 1
                    p["session_missing"] = sum(x[1] for x in counts.values())
                    p["session_received"] = sum(x[2] for x in counts.values())
                    store.packet(session, p)
                elif kind == "error":
                    raise RuntimeError(f"Mission Control refused a line: {line}")
            t, i = round(t + PERIOD_S, 3), i + 1
        store.end(session)
        OUT.write_bytes(store.archive(session))
        store.db.close()
    print(f"wrote {OUT}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python tests/make_mission_control_main_zip.py <path to Altair_Mission_Control on main>")
    main(sys.argv[1])
