"""Record where every output came from: inputs, parameters and code version."""

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def git_commit(root):
    """Short id of the last commit that changed this project's folder.

    "-dirty" means there are uncommitted changes inside this folder. Changes
    elsewhere in the repository (firmware, diagrams) are ignored, because they
    cannot change our results. The folder may be the whole repository or a
    sub-folder of a bigger one.
    """
    def run(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, check=True).stdout.strip()
    try:
        commit = run("log", "-1", "--format=%h", "--", ".")
        if not commit:  # nothing committed in this folder yet
            return "unknown"
        return commit + ("-dirty" if run("status", "--porcelain", "--", ".") else "")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def file_record(path, root):
    path = Path(path)
    try:
        name = str(path.relative_to(root))
    except ValueError:
        name = path.name
    return {"file": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write_meta(output, inputs, parameters, config):
    """Write <output>.meta.json next to an output file."""
    root = config["_root"]
    meta = {
        "output": Path(output).name,
        "built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_version": git_commit(root),
        "inputs": [file_record(p, root) for p in [*inputs, config["_file"]]],
        "parameters": parameters,
    }
    Path(f"{output}.meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta
