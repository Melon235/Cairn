"""Local, first-write-wins delivery for the G12 development evaluation.

No MCP, Git writes or credentials. The host serializes lab operations for one
workspace. A failed report validation or a later service outage cannot replace a
snapshot. Interrupted materialization may resume against exactly the first inputs.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def once(path, data):
    """Atomically publish complete bytes without replacing an existing file."""
    require(path.resolve() == path, "Non-canonical evidence path")
    if not path.exists():
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".partial-")
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(name, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(name)
        sync_dir(path.parent)
    require(path.is_file() and path.read_bytes() == data, "First evidence differs")


def relative(root, name):
    key = Path(name)
    require(
        not key.is_absolute()
        and key.as_posix() == name
        and ".." not in key.parts
        and key.suffix == ".py",
        "Invalid delivery path",
    )
    path = root / key
    require(path.resolve() == path, "Unexpected link in delivery")
    return path


def evidence(folder):
    return {
        name: digest((folder / name).read_bytes()) if (folder / name).exists() else None
        for name in ("opened.json", "read.json", "locate.json", "runs.jsonl", "handoff.jsonl")
    }


def verify(folder, record):
    """Verify even after a workspace is retired. Never consult the live checkout."""
    for name in ("first.json", "delivery.json"):
        file = folder / name
        require(
            file.resolve() == file and file.read_bytes() == encoded(record), "Seal mismatch"
        )
    require(evidence(folder) == record["observations"], "Observations changed")
    for path, h in record["files"].items():
        if h is not None:
            require(digest(relative(folder / "files", path).read_bytes()) == h, "File mismatch")


def matches(record, identity, current):
    require(
        all(record[k] == v for k, v in identity.items())
        and all(record[k] == v for k, v in current.items()),
        "Inputs changed after first lock",
    )


def seal(folder, project, *, identity, snapshot, timestamp, mono):
    """Lock identity and clock before copying files, validating any report or writing back."""
    opened = json.loads((folder / "opened.json").read_bytes())
    require(mono >= opened["mono"] and opened["case"] == identity["case"], "Invalid clock")
    pending = folder / "first.json"
    delivery = folder / "delivery.json"
    current = snapshot()
    observed = evidence(folder)
    if not pending.exists():
        require(not delivery.exists(), "Orphan delivery")
        first = dict(
            **identity,
            **current,
            observations=observed,
            time=timestamp,
            mono=mono,
            seconds=(mono - opened["mono"]) / 1e9,
        )
        once(pending, encoded(first))
    record = json.loads(pending.read_bytes())
    matches(record, identity, current)
    require(observed == record["observations"], "Observations changed after first lock")
    for name, h in record["files"].items():
        if h is None:
            continue
        path = relative(folder / "files", name)
        data = relative(project, name).read_bytes()
        require(digest(data) == h, "File changed during seal")
        if not path.parent.exists():
            path.parent.mkdir(parents=True)
            for parent in path.parents:
                sync_dir(parent)
                if parent == folder:
                    break
        once(path, data)
    matches(record, identity, snapshot())
    require(evidence(folder) == observed, "Observations changed during seal")
    once(delivery, encoded(record))
    verify(folder, record)
    return record


def locked(folder):
    return any((folder / name).exists() for name in ("first.json", "delivery.json"))


def accept_report(folder, source, validate):
    """The separately validated report is optional for grading, required for write-back."""
    record = json.loads((folder / "delivery.json").read_bytes())
    verify(folder, record)
    require(source.resolve() == source and source.is_file(), "Missing local report")
    require(source.stat().st_size <= 32768, "Oversized report")

    def distinct(items):
        require(len(dict(items)) == len(items), "Repeated report field")
        return dict(items)

    body = json.loads(source.read_bytes(), object_pairs_hook=distinct)
    require(isinstance(body, dict), "Expected report object")
    validate(body, record)
    once(folder / "report.json", encoded(body))
    return digest(encoded(body))


def verify_logs(folder):
    """Rebuild node observations after locking and before accepting a write-back."""
    from xml.etree import ElementTree

    seen = set()
    for ledger in ("runs.jsonl", "handoff.jsonl"):
        source = folder / ledger
        if not source.exists():
            continue
        require(source.resolve() == source, "Unexpected evidence link")
        for line in source.read_bytes().splitlines():
            row = json.loads(line)
            name = row["log"]
            log = folder / name
            require(name == str(row["start"]) + ".log" and name not in seen, "Bad log identity")
            seen.add(name)
            require(
                log.resolve() == log and digest(log.read_bytes()) == row["log_sha"],
                "Changed log",
            )
            xml = log.with_suffix(".xml")
            require(xml.resolve() == xml, "Unexpected result link")
            content = xml.read_bytes() if xml.exists() else None
            require(
                (digest(content) if content is not None else None) == row["xml_sha"],
                "Changed pytest output",
            )
            outcomes = {}
            if content is not None and row["exit"] != 124:
                for node in ElementTree.fromstring(content).iter("testcase"):
                    key = node.get("classname", "") + "::" + node.attrib["name"]
                    status = next(
                        (
                            s
                            for s in ("error", "skipped", "failure")
                            if node.find(s) is not None
                        ),
                        "passed",
                    )
                    outcomes[key] = "duplicate" if key in outcomes else status
            require(outcomes == row["outcomes"], "Outcome mismatch")
    require(seen == {f.name for f in folder.glob("[0-9]*.log")}, "Missing run record")
    require(
        {f.with_suffix(".log").name for f in folder.glob("[0-9]*.xml")} <= seen,
        "Missing XML record",
    )


def comparable(row):
    """Reject partial observations before projecting one assertion out of a suite."""
    return bool(row["xml_sha"] and row["outcomes"]) and (
        set(row["outcomes"].values()) <= {"failure", "passed"}
        and row["exit"] == int("failure" in row["outcomes"].values())
    )


def assertion_failures(folder, row):
    """Only compare assertion-like failures. A human must still check causality."""
    from xml.etree import ElementTree

    if not comparable(row):
        return False
    xml = (folder / row["log"]).with_suffix(".xml")
    require(xml.resolve() == xml, "Unexpected result path")
    data = xml.read_bytes()
    require(digest(data) == row["xml_sha"], "Changed test outcome")
    messages = [
        item.get("message", "") for item in ElementTree.fromstring(data).iter("failure")
    ]
    return len(messages) == list(row["outcomes"].values()).count("failure") and all(
        message == "AssertionError"
        or message.startswith(("assert ", "AssertionError:", "Failed: DID NOT RAISE "))
        for message in messages
    )
