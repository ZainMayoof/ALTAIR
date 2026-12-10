"""python -m altair_post pack: one ZIP of the explorer and its results, for a USB stick.

The ZIP holds explorer/ (the app) and outputs/dashboard/ (the last export), in the same
layout as this folder, plus START_HERE.txt. On any computer with Python 3, with no internet
and without installing this package:

    unzip altair_explorer_<date>.zip
    cd altair_explorer_<date>
    python3 -m http.server 8765        (Windows: py -m http.server 8765)
    open http://localhost:8765/explorer/

Nothing is analysed on that computer: it only shows what the last export wrote.
"""

import zipfile
from datetime import datetime, timezone

from .export import validate

START_HERE = """ALTAIR results explorer (offline copy)

1. Open a terminal in this folder (the one holding explorer/ and outputs/).
2. Run:  python3 -m http.server 8765      (Windows: py -m http.server 8765)
3. Open http://localhost:8765/explorer/ in a browser. No internet is needed.
4. Stop with Ctrl+C.

Exported {built} from run {run}. Adding new drop files needs the full pipeline
(python -m altair_post explore), not this copy.
"""


def pack(config):
    """Write the ZIP under outputs/ and return its path. Refuses an export that fails its checks."""
    root = config["_root"]
    dashboard = config["paths"]["dashboard"]
    if not (dashboard / "manifest.json").exists():
        raise FileNotFoundError("no outputs/dashboard/manifest.json: run python -m altair_post all --run <id> first")
    validate(dashboard)
    app = root / "explorer"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    name = f"altair_explorer_{stamp}"
    target = dashboard.parent / f"{name}.zip"
    import json
    manifest = json.loads((dashboard / "manifest.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, inside in [(app, "explorer"), (dashboard, "outputs/dashboard")]:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not path.name.startswith(".") and path.name != "CONTRACT.md":
                    z.write(path, f"{name}/{inside}/{path.relative_to(folder).as_posix()}")
        z.writestr(f"{name}/START_HERE.txt", START_HERE.format(
            built=manifest.get("built_at", "unknown"), run=manifest.get("run_id", "none")))
    return target
