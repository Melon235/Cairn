"""Check the examples and local documentation that ship in the source distribution."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from cairn import __version__
from cairn.server import TOOLS

ROOT = Path(__file__).parents[2]


def test_guide_names_every_live_tool_and_matches_the_launch_configuration():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == __version__
    guide = (ROOT / "docs/interface.md").read_text()
    documented = set(re.findall(r"^\| ([a-z_]+) \|", guide, flags=re.MULTILINE))
    assert documented == set(TOOLS)
    config = tomllib.loads((ROOT / "examples/mcp.toml").read_text())["mcp_servers"]
    assert set(config) == {"cairn"}
    assert config["cairn"]["args"] == ["serve", "--transport", "stdio"]
    assert set(config["cairn"]["env_vars"]) == {"CAIRN_CONFIG", "CAIRN_DSN"}


def test_published_demo_keeps_the_original_rule_and_archive_cutoff():
    lines = (ROOT / "docs/evidence/demo.jsonl").read_text().splitlines()
    first, second, third, stopped, published, recovered = map(json.loads, lines)
    assert [json.loads(line)["step"] for line in lines] == [
        "F1",
        "F2",
        "F3",
        "interrupted",
        "verified",
        "restored",
    ]
    assert len({e["receipt"] for e in (first, second, third)}) == 3
    assert first["decision"] == "approved" and second["retry_test"] == "passed"
    assert first["rule"] == third["active"] == recovered["rule"]
    assert third["effective"] is False and third["effect"] == "PROPOSED"
    assert stopped["exit"] == 73 and stopped["state"] == "BUILDING"
    assert stopped["cutoff"] == published["cutoff"] == recovered["cutoff"]
    assert published["attempts"] == 2 and published["receipts"] == 3
    assert recovered["receipts_equal"] and recovered["later_excluded"]
    contract = (ROOT / "examples/import_demo/contract.md").read_bytes()
    assert second["recovered_rule"] in contract.decode()
    assert hashlib.sha256(contract).hexdigest() == recovered["source"]


def test_demo_requires_an_explicit_dsn_even_in_keep_mode(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", ROOT / "examples/import_demo/run.py", "--keep"],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path)},
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 2 and b"CAIRN_DSN" in result.stderr
    assert not list(tmp_path.iterdir())


def test_local_guide_links_resolve():
    for guide in [ROOT / "README.md", *(ROOT / "docs").rglob("*.md")]:
        text = guide.read_text()
        for link in re.findall(r"\]\((?!https?://)([^)]+)\)", text):
            target, _, fragment = link.partition("#")
            location = (guide.parent / target).resolve() if target else guide
            assert location.is_relative_to(ROOT) and location.exists(), (guide, link)
            if fragment:
                headings = re.findall(r"^#+ (.+)$", location.read_text(), flags=re.MULTILINE)
                assert fragment in {h.lower().replace(" ", "-") for h in headings}, (
                    guide,
                    link,
                )
