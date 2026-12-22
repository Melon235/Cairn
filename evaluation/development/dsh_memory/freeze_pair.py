"""Offline-only preparation and immutable admission checks before model calls."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from common import (
    BASELINE,
    HERE,
    OLD_SEAL,
    POLICY,
    QUESTIONS,
    RUNNER,
    W,
    derived,
    guard,
    identity,
    original,
    task,
)
from freeze import calibration
from judge import CASES, observe
from measurement import self_test
from runtime import read, sha, source, stamp, tree, write
from session import make_session, reader, recall_request
from verify_metrics import check_behavior, check_rework, check_usage


def material(q, prev):
    base, info = source(q)
    clean = tree(base)
    del clean[".cairn/project.yaml"]
    assert info == prev["origin"] and stamp(clean) == prev["input"]
    local = base.parent
    assert read(local / "input.json") == {"tree": prev["input"]}
    verify = read(local / "reimport.json")
    imported = read(local / "build.json")
    published = read(local / "material.json")
    assert info["start"] == verify["head"] == imported["head"]
    assert (
        verify["reimported"] == 0
        and verify["records"] == imported["created"] == imported["files"]
    )
    assert (
        imported["commits"] == 1800
        and len(imported["receipts"]) == (imported["files"] + 31) // 32
    )
    assert prev["history"]["history_sha256"] == imported["history_sha256"]
    assert verify["facts_sha256"] == imported["facts_sha256"]
    assert verify["memory_revision"] == imported["memory_revision"]
    assert published["start_revision"] == verify["memory_revision"]
    text = task(q)
    expected = read(local / "expected.json")
    assert expected["head"] == info["start"] and expected["revision"] == published["revision"]
    assert not expected.get("degraded") and expected["evidence"]
    assert calibration(q) == prev["tests"]
    base_events = read(W / "calibration" / q / "base.json")["events"]
    visible = sorted(
        k
        for k, v in base_events.items()
        if v == "pass" and k not in CASES[q].get("retired", [])
    )
    assert all(str(n) not in text for n in CASES)
    return dict(
        origin=info,
        input=prev["input"],
        task=text,
        task_sha256=sha(text.encode()),
        original_task=prev["task_sha256"],
        suites=CASES[q]["suites"],
        retired=CASES[q].get("retired", []),
        minimum_count=len(visible),
        minimum_sha256=stamp(visible),
        tests=prev["tests"],
        import_result=imported,
        repeat=verify,
        material=published,
        history={**imported, "memory_revision": published["revision"]},
        memory_sha256=sha((local / "expected.json").read_bytes()),
        ranking=expected["ranking"],
        preflight=read(local / "offline.json"),
    )


def manifest():
    guard()
    prior = original()
    d = Path(os.environ["D"])
    assert read(d / "@deepseek-ai/dsh/package.json")["version"] == prior["runner"]
    assert sha((d / ".bin/dsh").read_bytes()) == prior["dsh_entry"]
    assert sha(Path("/usr/bin/node").read_bytes()) == prior["node"]
    assert stamp(tree(W / "deps")) == prior["test_dependencies"]
    assert (W / "inspect/image").read_text().strip() == prior["image"]
    assert os.environ.get("DOCKER_HOST", "unix://").startswith("unix://")
    assert subprocess.check_output(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]
    ).startswith(b"unix://")
    hashes = {}
    for name, body in derived().items():
        assert (RUNNER / name).read_bytes() == body and not (RUNNER / name).is_symlink()
        hashes[name] = sha(body)
    return {
        "format": 2,
        "product": BASELINE,
        "expanded_sha256": OLD_SEAL,
        "files": identity(),
        "derived": hashes,
        "policy": POLICY,
        "tasks": {q: material(q, prior["tasks"][q]) for q in QUESTIONS},
        **{
            k: prior[k]
            for k in (
                "model",
                "order",
                "runner",
                "dsh_entry",
                "node",
                "image",
                "test_dependencies",
            )
        },
    }


def prepare():
    assert not (W / "runs").exists() and not (W / "meter.json").exists()
    RUNNER.mkdir(exist_ok=True)
    for name, body in derived().items():
        p = RUNNER / name
        if p.exists():
            assert not p.is_symlink() and p.read_bytes() == body
        else:
            p.write_bytes(body)
            p.chmod(0o500 if name == "container.py" else 0o400)
    for q in QUESTIONS:
        home = W / "cases" / q
        prior = original()["tasks"][q]
        write(home / "input.json", {"tree": prior["input"]})
        expected = reader(q, "dsh-recall", recall_request(task(q)))
        write(home / "expected.json", expected)
        print(
            q,
            "initial retrieval",
            expected["ranking"],
            [r["kind"] for r in expected["evidence"]],
            "wiki",
            len(expected["wiki"]),
            "deferred",
            len(expected.get("more", [])),
            flush=True,
        )


def fake_host(host, labels):
    """Use the expanded replay's local Messages stub. Exercise the actual shared check."""
    source_code = derived()["host.py"].decode()
    snippet = source_code[source_code.index("def fake(") : source_code.index("class Relay")]
    old = "printf ok > .probe && check utils_tests.test_module_loading"
    assert snippet.count(old) == 1 and all(
        label.replace("_", "").replace(".", "").isalnum() for label in labels
    )
    exec(
        compile(snippet.replace(old, "check " + " ".join(labels)), "offline", "exec"),
        host.__dict__,
    )


def preflight_detail(q):
    """Probe the first deferred address only through a separate offline mock session."""
    cls, host = make_session()
    source_code = derived()["host.py"].decode()
    snippet = source_code[source_code.index("def fake(") : source_code.index("class Relay")]
    assert snippet.count('name="bash"') == 1
    snippet = snippet.replace('name="bash"', 'name="cairn_read"')
    left = snippet.index("partial_json=compact(")
    right = snippet.index("    else:", left)
    snippet = (
        snippet[:left]
        + 'partial_json=compact({"ref":"D1","offset":0}),\n        )\n'
        + snippet[right:]
    )
    exec(compile(snippet, "offline", "exec"), host.__dict__)
    with tempfile.TemporaryDirectory(dir=W) as tmp:
        folder = Path(tmp) / "detail"
        session = cls(folder, q, "B")
        result = session.execute(180)
        assert result["final"] and not result["fault_types"] and result["status"] == 0
        [readback] = session.details
        assert readback["state"] == "returned" and readback["after"] == 1
        item = next(r for r in read(folder / "report.json")["items"] if r["ref"] == "D1")
        assert item["details"] == [1] and item["detailRequests"] == [2]
        assert not item["citations"]
        return dict(ref="D1", reads=1, carried=1, citations=0, bytes=readback["bytes"])


def preflight(q):
    assert q in QUESTIONS
    home = W / "cases" / q
    baseline = read(W / "calibration" / q / "base.json")
    labels = [
        r["test_path"][6:].removesuffix(".py").replace("/", ".") + "." + r["test_symbol"]
        for r in read(HERE / "lessons.json")[q]
    ]
    assert len(labels) == len(set(labels)) == len(read(home / "material.json")["lessons"])
    result = observe(home / "base", labels) if labels else {"exit": 0, "events": {}}
    assert result["exit"] == 0 and result["events"] == dict.fromkeys(labels, "pass"), result
    offline = {"lesson_tests": result["events"]}
    for arm in "AB":
        cls, host = make_session()
        fake_host(host, CASES[q]["suites"])
        with tempfile.TemporaryDirectory(dir=W) as tmp:
            folder = Path(tmp) / "preflight"
            session = cls(folder, q, arm)
            result = session.execute(280)
            assert not result["fault_types"] and result["final"] and result["status"] == 0
            assert len(session.wire) == 2 and len(session.checks) == 1
            check = session.checks[0]
            assert check["status"] == 0 and check["events"] == baseline["events"]
            assert result["tree"] == read(home / "input.json")["tree"]
            assert all(
                x["exact"] == (arm == "B") and x["max_tokens"] == 131072 for x in session.wire
            )
            assert session.trace_received == (arm == "B")
            if arm == "B":
                report = read(folder / "report.json")
                assert (
                    report["context"]["includedRequests"] == [1, 2]
                    and report["terminal"] == "completed"
                )
                assert len(read(folder / "catalog.json")["items"]) == len(report["items"])
            offline[arm] = dict(
                requests=len(session.wire),
                trace=session.trace_received,
                self_check_sha256=stamp(check["events"]),
                passed=baseline["passed"],
                transmitted_memory=all(x["exact"] for x in session.wire),
            )
            print(q, arm, offline[arm], flush=True)
    if read(home / "expected.json").get("more"):
        offline["detail_probe"] = preflight_detail(q)
        print(q, "offline detail", offline["detail_probe"], flush=True)
    write(home / "offline.json", offline)


def freeze():
    self_test()
    check_behavior()
    check_rework()
    check_usage()
    f = manifest()
    assert not (W / "runs").exists() and not (W / "meter.json").exists()
    for q, m in f["tasks"].items():
        assert (
            m["preflight"]["A"]["self_check_sha256"] == m["preflight"]["B"]["self_check_sha256"]
        )
        assert m["preflight"]["B"]["trace"] and not m["preflight"]["A"]["trace"]
        assert reader(q, "dsh-recall", recall_request(m["task"])) == read(
            W / "cases" / q / "expected.json"
        )
    target = W / "freeze.json"
    assert not target.exists()
    write(target, f)
    target.chmod(0o400)
    write(W / "meter.json", [])
    print("Protocol SHA-256", sha(target.read_bytes()))


if __name__ == "__main__":
    guard()
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif len(sys.argv) == 3 and sys.argv[1] == "offline":
        preflight(sys.argv[2])
    elif sys.argv[1:] == ["freeze"]:
        freeze()
    else:
        sys.exit("Choose prepare, offline QUESTION, or freeze.")
