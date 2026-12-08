"""python -m altair_post explore: show the map explorer in the browser.

A web page opened straight from disk (file://) is not allowed to read data
files, so we start a tiny web server on this computer only (127.0.0.1, never
the network) that serves two folders:

    http://127.0.0.1:<port>/                     the app      (postprocessing/explorer/)
    http://127.0.0.1:<port>/data/<file>          the results  (outputs/dashboard/)
    http://127.0.0.1:<port>/outputs/dashboard/<file>   the same results, other spelling

On drop day it also takes the drop's files from the page (The drop, "Add drop files"):

    POST /api/check     describe each file and say what is wrong, save nothing
    POST /api/add-run   save the files as a new run folder, then analyse it

Both use the same checks as 'python -m altair_post add-run'. A run folder that exists is
never overwritten. Requests from other web sites are refused.

Works the same on macOS and Windows. Stop it with Ctrl+C.
"""

import base64
import functools
import http.server
import json
import threading
import webbrowser
from pathlib import Path
from urllib.parse import unquote, urlsplit

DATA_PREFIXES = ("/data/", "/outputs/dashboard/")


class Handler(http.server.SimpleHTTPRequestHandler):
    """Serves the app folder, and the results folder under /data/."""

    def __init__(self, *args, app=None, data=None, config=None, **kwargs):
        self.app, self.data, self.config = Path(app), Path(data), config
        super().__init__(*args, directory=str(self.app), **kwargs)

    def do_POST(self):
        route = urlsplit(self.path).path
        if route not in ("/api/check", "/api/add-run") or self.config is None:
            return self.send_error(404)
        # Only this page may post: another web site open in the browser must not be able
        # to write run folders. (A JSON body also makes the browser refuse such requests.)
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            return self.send_error(403, "requests from other sites are refused")
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send_error(415, "send JSON")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            uploads = decode_uploads(body.get("files", []), self.config)
            run_id = str(body.get("run_id", ""))
        except (ValueError, TypeError) as error:
            return self.reply({"ok": False, "problems": [f"could not read the request: {error}"]})
        if route == "/api/check":
            return self.reply(check_uploads(run_id, uploads, self.config))
        return self.reply(add_run(run_id, uploads, self.config))

    def reply(self, answer):
        payload = json.dumps(answer).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def translate_path(self, path):
        return str(resolve(path, self.app, self.data))

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")  # always show the latest export
        super().end_headers()

    def log_message(self, *args):  # keep the terminal quiet
        pass


def decode_uploads(files, config):
    """[(kind, name, bytes)] from the page's [{name, data (base64)}]; kind None = not used."""
    from . import intake
    found = []
    for item in files:
        name = intake.safe_name(item["name"])
        data = base64.b64decode(item["data"], validate=True)
        found.append((intake.guess_kind(name, data, config), name, data))
    return found


def check_uploads(run_id, uploads, config):
    """What each file is and what is wrong, without saving anything."""
    from . import intake
    files, problems = [], []
    run_problem = intake.check_run_id(run_id, config)
    if run_problem:
        problems.append(f"run name: {run_problem}")
    for kind, name, data in uploads:
        if kind is None:
            files.append({"name": name, "kind": None, "ok": True, "text": "not used (unknown type)"})
            continue
        result = intake.inspect_upload(kind, name, data, config)
        files.append({"name": name, "kind": kind, "ok": result["ok"],
                      "text": intake.KINDS[kind] + (f": {result['summary']}" if result["ok"] and result["summary"] else "")
                              if result["ok"] else "; ".join(result["problems"])})
        if not result["ok"]:
            problems.append(f"{name}: " + "; ".join(result["problems"]))
    if not any(kind in ("mission_zip", "telemetry", "sd_log", "serial") for kind, _, _ in uploads):
        problems.append("a run needs telemetry: the Mission Control ZIP or CSV, the SD log or the serial lines")
    return {"ok": not problems, "files": files, "problems": problems}


def add_run(run_id, uploads, config):
    """Save, then analyse (same as python -m altair_post all --run <run_id>)."""
    from . import intake
    checked = check_uploads(run_id, uploads, config)
    if not checked["ok"]:
        return {**checked, "saved": False}
    try:
        folder = intake.save_run(run_id, [u for u in uploads if u[0] is not None], config)
    except ValueError as error:
        return {"ok": False, "saved": False, "problems": [str(error)], "files": checked["files"]}
    ok, log = intake.process_run(run_id, config)
    tail = "\n".join(log.strip().splitlines()[-15:])
    return {"ok": ok, "saved": True, "folder": str(folder), "log": tail,
            "problems": [] if ok else ["the files were saved but the analysis failed: see the log"]}


def resolve(url_path, app, data):
    """The file a URL path points to: /data/... in the results, anything else in the app."""
    route = unquote(urlsplit(url_path).path)
    for prefix in DATA_PREFIXES:
        if route.startswith(prefix):
            return safe_join(Path(data), route[len(prefix):])
    return safe_join(Path(app), route.lstrip("/"))


def safe_join(root, relative):
    """root/relative, refusing anything that would leave root (for example '../')."""
    root = root.resolve()
    target = (root / relative).resolve()
    if target != root and root not in target.parents:
        return root / "__outside__"  # does not exist: the server answers 404
    return target


def serve(config, port=8765, open_browser=True):
    app = Path(config["_root"]) / "explorer"
    data = config["paths"]["dashboard"]
    if not (app / "index.html").exists():
        raise FileNotFoundError(f"the explorer app is missing: {app / 'index.html'}")
    if not data.exists():
        raise FileNotFoundError("no results yet: run 'python -m altair_post export' first")
    handler = functools.partial(Handler, app=app, data=data, config=config)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"ALTAIR explorer: {url}  (results from {data})\nPress Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
