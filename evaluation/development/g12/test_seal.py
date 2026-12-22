"""G12 failure boundaries. The lab serializes operations per project."""

import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "g12_local_seal", Path(__file__).with_name("seal.py")
)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


@pytest.fixture
def trial(tmp_path):
    repo = tmp_path / "project"
    folder = tmp_path / "event"
    folder.mkdir()
    (repo / "src").mkdir(parents=True)
    (folder / "opened.json").write_text('{"case":"example","mono":1000}')
    (folder / "runs.jsonl").write_text("first observations")
    (repo / "src/code.py").write_bytes(b"one")
    identity = dict(case="example", start="origin", check_scope={"runner": "python"})

    def snapshot():
        h = s.digest((repo / "src/code.py").read_bytes())
        files = {"src/code.py": h}
        return dict(files=files, production=files, tests={}, scope=[])

    def lock(t=2, take=snapshot):
        return s.seal(
            folder,
            repo,
            identity=identity,
            snapshot=take,
            timestamp=t,
            mono=1000 + t * 10**9,
        )

    return folder, repo, lock, identity, snapshot


def test_first_clock_unchanged_if_report_or_service_fails(trial):
    folder, repo, lock, *_ = trial
    r = lock()
    assert s.locked(folder) and r["seconds"] == 2
    data = folder / "delivery.json"
    inode = data.stat().st_ino
    report = repo.parent / "report.json"
    for invalid in ("{", "null", '{"s":1,"s":2}'):
        report.write_text(invalid)
        with pytest.raises(ValueError):
            s.accept_report(folder, report, lambda *_: None)
        assert lock(40) == r and not (folder / "report.json").exists()
    report.write_text('{"summary":"ok"}')

    def unavailable(*args):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        s.accept_report(folder, report, unavailable)
    assert lock(80) == r
    h = s.accept_report(folder, report, lambda *_: None)
    assert s.digest((folder / "report.json").read_bytes()) == h
    report.write_text('{"summary":"changed"}')
    with pytest.raises(ValueError):
        s.accept_report(folder, report, lambda *_: None)
    assert lock(120) == r and data.stat().st_ino == inode


@pytest.mark.parametrize("change", ["file", "evidence", "runtime", "case"])
def test_new_inputs_do_not_replace_delivery(trial, change):
    f, repo, seal, identity, _ = trial
    before = seal()
    if change == "file":
        (repo / "src/code.py").write_text("two")
    if change == "evidence":
        (f / "runs.jsonl").write_text("changed")
    if change == "runtime":
        identity["check_scope"]["runner"] = "different"
    if change == "case":
        identity["case"] = "other"
    with pytest.raises(ValueError):
        seal(100)
    assert json.loads((f / "delivery.json").read_bytes()) == before
    assert (f / "files/src/code.py").read_bytes() == b"one"


@pytest.mark.parametrize("when", ["files", "delivery"])
def test_resume_interrupted_copy_requires_original_snapshot(trial, monkeypatch, when):
    f, repo, lock, *_ = trial
    once = s.once

    def interrupt(path, data):
        if (when == "files" and path.name == "code.py") or path.name == "delivery.json":
            raise OSError("disk full")
        once(path, data)

    monkeypatch.setattr(s, "once", interrupt)
    with pytest.raises(OSError):
        lock()
    assert s.locked(f) and not (f / "delivery.json").exists()
    monkeypatch.setattr(s, "once", once)
    (repo / "src/code.py").write_text("replacement")
    with pytest.raises(ValueError):
        lock(45)
    (repo / "src/code.py").write_text("one")
    assert lock(90)["seconds"] == 2


def test_mutation_during_copy_cannot_publish(trial):
    f, repo, lock, _, snapshot = trial

    def unstable():
        data = snapshot()
        (repo / "src/code.py").write_text("new")
        return data

    with pytest.raises(ValueError):
        lock(take=unstable)
    assert s.locked(f) and not (f / "delivery.json").exists()


@pytest.mark.parametrize(
    "path", ["../outside.py", "/outside.py", "src/./x.py", "src//x.py", "src/file.txt"]
)
def test_invalid_paths_blocked(trial, path):
    with pytest.raises(ValueError):
        s.relative(trial[1], path)


def test_symlink_and_altered_evidence_blocked(trial):
    f, repo, lock, *_ = trial
    (f / "files").symlink_to(repo, target_is_directory=True)
    with pytest.raises(ValueError):
        lock()
    (f / "files").unlink()
    record = lock()
    (f / "files/src/code.py").write_text("changed")
    with pytest.raises(ValueError):
        s.verify(f, record)


def test_concurrent_first_write_has_one_winner(tmp_path):
    path = tmp_path / "only"

    def write(i):
        try:
            s.once(path, str(i).encode() * 8192)
        except ValueError:
            return None
        return i

    with ThreadPoolExecutor(6) as pool:
        winners = [v for v in pool.map(write, range(6)) if v is not None]
    assert len(winners) == 1
    assert path.read_bytes() == str(winners[0]).encode() * 8192


@pytest.mark.parametrize("kind", ["runs", "handoff"])
@pytest.mark.parametrize("damage", ["missing", "log", "xml", "outcomes", "link", "extra"])
def test_verify_evidence(tmp_path, kind, damage):
    log = tmp_path / "23.log"
    xml = tmp_path / "23.xml"
    log.write_bytes(b"raw")
    xml.write_bytes(
        b'<testsuite><testcase classname="a" name="b"><failure/></testcase></testsuite>'
    )
    row = dict(
        start=23,
        exit=1,
        log=log.name,
        log_sha=s.digest(log.read_bytes()),
        xml_sha=s.digest(xml.read_bytes()),
        outcomes={"a::b": "failure"},
    )
    ledger = tmp_path / (kind + ".jsonl")
    ledger.write_bytes(s.encoded(row))
    s.verify_logs(tmp_path)
    if damage == "missing":
        xml.unlink()
    elif damage == "log":
        log.write_bytes(b"r")
    elif damage == "xml":
        xml.write_bytes(b"<testsuite/>")
    elif damage == "link":
        log.rename(tmp_path / "other")
        log.symlink_to(tmp_path / "other")
    elif damage == "extra":
        (tmp_path / "42.xml").write_bytes(b"")
    else:
        ledger.write_bytes(s.encoded(dict(row, outcomes={})))
    with pytest.raises(ValueError):
        s.verify_logs(tmp_path)


@pytest.mark.parametrize(
    "extra", ["duplicate", "error", "skipped", "unknown", "failure", "passed"]
)
def test_extra_node_excludes_incomplete_runs(extra):
    row = dict(exit=1, xml_sha="1" * 64, outcomes={"node": "failure", "other": extra})
    assert s.comparable(row) == (extra in {"passed", "failure"})
    assert not s.comparable(dict(row, exit=0))
    assert not s.comparable(dict(row, xml_sha=None))


@pytest.mark.parametrize(
    "message,eligible",
    [
        ("assert 3 == 5", True),
        ("AssertionError: invalid", True),
        ("AssertionError", True),
        ("Failed: DID NOT RAISE ValueError", True),
        ("ImportError: missing", False),
        ("ModuleNotFoundError: foo", False),
        ("AttributeError: new method", False),
        ("Failed: Timeout", False),
        ("", False),
    ],
)
def test_only_compare_visible_assertion_failures(tmp_path, message, eligible):
    xml = tmp_path / "33.xml"
    xml.write_text(f'<testcase><failure message="{message}"/></testcase>')
    row = dict(
        log="33.log", xml_sha=s.digest(xml.read_bytes()), exit=1, outcomes={"node": "failure"}
    )
    assert s.assertion_failures(tmp_path, row) is eligible
    xml.write_bytes(b"")
    with pytest.raises(ValueError):
        s.assertion_failures(tmp_path, row)
