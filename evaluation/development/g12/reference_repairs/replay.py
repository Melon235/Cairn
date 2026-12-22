"""Replay only G11 reference implementations and project tests, never the contestants.

Supply the local reviewed Git bundle as a bare --repo, the G11 evidence directory
or the private G12 copy of its six test suites as --previous, an offline AtlasRAG
interpreter and a new --out directory. The G11 freeze is never altered.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parents[1] / "g11"
sys.path.insert(0, str(OLD))
import extra  # noqa: E402
from material import material, screen, sha, sources  # noqa: E402

SLOTS = {
    "H01": "pearl",
    "H03": "ginger",
    "H04": "basil",
    "H05": "linen",
    "X01": "daisy",
    "X04": "olive",
}
ADDITIONS = {
    "H01": """
async def test_loop_owner_with_explicit_loop(monkeypatch):
    loop = asyncio.get_running_loop()
    host = threading.get_ident()
    queue = []
    touching = []
    set_event = asyncio.Event.set
    def audited(event):
        touching.append(threading.get_ident())
        return set_event(event)
    def publish():
        c = StreamChannel(session_id="case", server_config=ServerConfig(), loop=loop)
        c.mark_admitted("ticket")
        send(c, 20)
        queue.append(c)
    monkeypatch.setattr(asyncio.Event, "set", audited)
    worker(publish)
    channel, = queue
    assert channel.pending_cross_thread_count == 1
    assert all(t == host for t in touching)
    await asyncio.wait_for(channel.accepted_event.wait(), 2)
    assert read(channel) == [20]
""",
    "H03": """
@pytest.mark.asyncio
async def test_malformed_instance_and_provider_bug_are_distinct():
    with pytest.raises(AttributeError, match="inside"):
        await run("q", AttributeError("inside"), "q")
    result = await run("q", object.__new__(QueryRewriteOutput), "q")
    assert result.attempt_reasons == ("INVALID","ACCEPTED")
""",
    "X04": """
def test_bad_unchanged_path():
    full = (row(A), row(B))
    assert gate(book(full, same=()), full).status is ReadinessStatus.READY
    reasons = gate(book(full, same=([],)), full).reasons
    assert set(reasons) == {"ACCOUNTING_MISMATCH","INVALID_PATHS"}
""",
}


def repaired(args, q, reference):
    patch = (
        (HERE / "repairs.md")
        .read_text()
        .split("## " + q["id"] + " · " + q["reference"] + "\n\n~~~diff\n")[1]
        .split("~~~")[0]
    )
    names = re.findall(r"^\+\+\+ b/(.+)$", patch, flags=re.MULTILINE)
    assert names and len(set(names)) == len(names)
    data = dict(reference)
    with tempfile.TemporaryDirectory(dir=args.out) as temp:
        tree = Path(temp)
        subprocess.run(["git", "init", "-q", tree], check=True)
        for name in names:
            dest = tree / name
            assert name.startswith(("src/atlasrag/", "benchmarks/")) and name.endswith(".py")
            assert dest.resolve().is_relative_to(tree)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(screen.git(args.repo, "show", q["reference"] + ":" + name))
        subprocess.run(
            ["git", "apply", "--whitespace=error", "-"],
            input=patch.encode(),
            cwd=tree,
            check=True,
        )
        data.update({k: (tree / k).read_bytes() for k in names})
    return data


def store(out, name, result, overlay):
    result["sources"] = {k: sha(d) for k, d in overlay.items()}
    xml = out / (name + ".xml")
    result["xml_sha256"] = sha(xml.read_bytes()) if xml.is_file() else None
    with (out / (name + ".json")).open("x") as f:
        json.dump(result, f, indent=2, sort_keys=True)
    print(
        name,
        result["exit"],
        len(result["outcomes"]),
        "failed",
        list(result["outcomes"].values()).count("failure"),
        flush=True,
    )
    assert (
        result["xml_sha256"]
        and result["outcomes"]
        and set(result["outcomes"].values()) <= {"passed", "failure"}
    )
    assert result["exit"] == int("failure" in result["outcomes"].values())


def check(args, ident, slot):
    q, files = material(args.repo, ident)
    original = sources(args.repo, ident)
    fixed = repaired(args, q, original)
    locked = json.loads((OLD / "calibration.json").read_bytes())[ident]
    assert {k: sha(data) for k, data in files.items()} == locked["tests"]
    probe = "tests/test_g11_" + ident.lower() + ".py"
    additions = ADDITIONS.get(ident, "")
    files[probe] += additions.encode()
    q["selectors"][probe].extend(re.findall(r"def (test_\w+)\(", additions))
    args.submission = args.previous / "events" / slot
    delivery = json.loads((args.submission / "delivery.json").read_bytes())
    assert delivery["case"] == ident and delivery["start"] == q["start"]
    previous = json.loads((args.previous / "edges" / slot / "edges.json").read_bytes())[
        "reference"
    ]
    expected = set(locked["start_outcomes"])
    for label, overlay in [("old", original), ("fixed", fixed)]:
        name = ident + "-" + label
        base = screen.probe(args, q, label, files, overlay)
        store(args.out, name, base, overlay)
        states = base["outcomes"]
        assert expected <= states.keys() and all(states[k] == "passed" for k in expected)
        assert len(states) == len(expected) + int(bool(additions))
        assert base["exit"] == int(label == "old" and ident in {"H01", "H03"})
        historic = extra.run(
            args, name + "-added", delivery, delivery["tests"], reference=overlay
        )
        store(args.out, name + "-added", historic, overlay)
        assert historic["submission"] == previous["submission"]
        assert historic["outcomes"].keys() == previous["outcomes"].keys()
        if label == "old":
            assert historic["outcomes"] == previous["outcomes"] and historic["exit"] == 1
        else:
            assert historic["exit"] == 0


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "previous", "python", "out"):
        cli.add_argument("--" + name, required=True, type=Path)
    config = cli.parse_args()
    config.out = config.out.resolve()
    config.out.mkdir()
    config.repo = config.repo.resolve()
    config.python = config.python.absolute()
    for case, name in SLOTS.items():
        check(config, case, name)
