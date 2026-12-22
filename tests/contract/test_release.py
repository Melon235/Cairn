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
from cairn.changes import ChangeReceipt
from cairn.models import MemoryRecord
from cairn.pages import WikiPage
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


def test_wiki_evidence_links_both_page_versions_to_the_same_rule_and_receipt():
    events = (ROOT / "docs/evidence/wiki-g1.jsonl").read_text().splitlines()
    rule, create, update, read = map(json.loads, events)
    raw = rule["record"]
    version = raw.pop("record_version")
    record = MemoryRecord.model_validate(raw)
    assert record.record_version == version and record.lifecycle == "accepted"
    assert rule["decision"] == "approved" and record.kind == "ENGINEERING_CONVENTION"
    before, after = (event["result"]["page"] for event in (create, read))
    for event, page in ((create, before), (read, after)):
        digest = page.pop("page_version")
        parsed = WikiPage.model_validate(page)
        assert parsed.page_version == digest == event["result"]["latest_page_version"]
        (ref,) = parsed.references
        assert (ref.memory_id, ref.record_version) == (record.memory_id, version)
        assert ref.sources == record.sources
    assert before["page_id"] == after["page_id"] == "capture-retry"
    assert before["sections"][0] == after["sections"][0]
    assert before["sections"][1]["body"] != after["sections"][1]["body"]
    receipt = ChangeReceipt.model_validate(update["receipt"])
    assert receipt.memory_revision == read["result"]["memory_revision"]
    assert receipt.wiki_results[0].page_version == read["result"]["latest_page_version"]
    assert receipt.wiki_results[0].page_version != create["result"]["latest_page_version"]
    assert update["identical_replay"] and update["stale_page"] == "REVISION_CONFLICT"
    assert update["changed_payload"] == "IDEMPOTENCY_KEY_REUSED" and read["cli_section_matches"]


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


def _fragment_exists(location, fragment):
    text = location.read_text()
    if location.suffix != ".md":
        line = re.fullmatch(r"L([1-9]\d*)(?:-L([1-9]\d*))?", fragment)
        if not line:
            return False
        first, last = line.groups()
        return int(first) <= int(last or first) <= len(text.splitlines())
    headings = re.findall(r"^#+ (.+)$", text, flags=re.MULTILINE)
    return fragment in {h.lower().replace(" ", "-") for h in headings}


def test_source_link_bounds(tmp_path):
    source = tmp_path / "briefs.json"
    source.write_text("[\n  1\n]\n")
    assert _fragment_exists(source, "L3") and _fragment_exists(source, "L1-L3")
    for invalid in ("L0", "L4", "L1-L4", "L2-L1", "L01", "L1-"):
        assert not _fragment_exists(source, invalid)


def test_local_guide_links_resolve():
    for guide in [ROOT / "README.md", *(ROOT / "docs").rglob("*.md")]:
        text = guide.read_text()
        for link in re.findall(r"\]\((?!https?://)([^)]+)\)", text):
            target, _, fragment = link.partition("#")
            location = (guide.parent / target).resolve() if target else guide
            assert location.is_relative_to(ROOT) and location.exists(), (guide, link)
            if fragment:
                assert _fragment_exists(location, fragment), (guide, link)
