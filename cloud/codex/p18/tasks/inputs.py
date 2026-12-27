"""Verify the third public release and the two upstream material sets without extracting them."""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = Path("/ops") if HERE == Path("/cases") else HERE.parents[1] / "p17/tasks"
sys.path.insert(0, str(PREVIOUS))
import materials  # noqa: E402

EXTRA = Path("/workspace/cairn-p18-input")
LEGACY = materials.PUBLIC
WEB = json.loads((HERE / "bottle.json").read_bytes())
require = materials.require
sha = materials.sha


def check_web(root):
    before = set(materials.MANIFEST)
    require("bottle" not in before, "Conflicting project")
    materials.MANIFEST["bottle"] = WEB
    try:
        files = materials.verify(root, "bottle")
    finally:
        del materials.MANIFEST["bottle"]
    # The release tool adds egg_info fields. Only the original Git blob enters the build.
    config = files["setup.cfg"].removesuffix(b"\n[egg_info]\ntag_build = \ntag_date = 0\n\n")
    require(
        materials.git_blob(config) == WEB["git_config"] and sha(config) == WEB["setup_sha256"],
        "Build configuration mismatch",
    )
    files["setup.cfg"] = config
    return files


def toolset(legacy, extra):
    files = {}
    for key in WEB["build_from_dotenv"]:
        (entry,) = [
            name
            for name in materials.MANIFEST["dotenv"]["files"]
            if name.endswith(".whl") and name.split("-")[0] == key
        ]
        files[entry] = (legacy / "dotenv", materials.MANIFEST["dotenv"]["files"][entry])
    for entry, checksum in WEB["files"].items():
        if entry.endswith(".whl"):
            files[entry] = (extra / "bottle", checksum)
    data = {}
    for name, (folder, checksum) in files.items():
        body = materials.regular(folder, name).read_bytes()
        require(sha(body) == checksum, "Wheel drift")
        data[name] = body
    return data


def download():
    # Reuse the PyPI HTTPS origin, upload cutoff, SHA-256 and exclusive publication checks.
    require(
        materials.PUBLIC == LEGACY and "bottle" not in materials.MANIFEST, "Unexpected root"
    )
    materials.MANIFEST["bottle"] = WEB
    materials.PUBLIC = EXTRA
    try:
        materials.download("bottle")
    finally:
        materials.PUBLIC = LEGACY
        del materials.MANIFEST["bottle"]


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    options = parser.parse_args()
    require(__debug__ and not os.environ.get("GITHUB_ACTIONS"), "Cloud only")
    for project in ("dotenv", "sqlite"):
        verified = materials.verify(LEGACY, project)
        print("VERIFIED_INPUT", project, len(verified))
    if options.download:
        download()
    print("VERIFIED_INPUT bottle", len(check_web(EXTRA)), "WHEELS", len(toolset(LEGACY, EXTRA)))
