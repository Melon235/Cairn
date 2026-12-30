"""Two fresh installs per delivered tree. Only the grader can mount the sealed tests."""

import secrets
import sys
from pathlib import Path

from cairn_continuity.use import Grade, Trace, assess
from cloud.codex.p21 import packet
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
)
from cloud.codex.p23 import common

from . import assign, choice, effect, material, modify, plan


def version():
    return digest(
        [
            modify.version(),
            {k: sha(file(material.HERE / k)) for k in ("verdict.py", "effect.py")},
        ]
    )


def packet_for(pins, row):
    """Render the delivered bytes. Omit arm, history, trace and first-pass score."""
    p = row["cell"]["project"]
    base = assign.data(pins, p, "subjects")
    labels = assign.data(pins, p, "labels")
    target = labels["targets"][plan.QUERIES.index(row["cell"]["kind"])]
    files = base["before"] | base["delta"] | row["payload"]["delta"]
    exact(digest(common.hashes(files)), row["payload"]["snapshot"])
    return dict(files=files, tests=labels["tests"], target=target)


def validate_result(pin, package, selected, result):
    """Require the execution to agree with the separately qualified binaries."""
    exact(sorted(result), ["answers", "checks", "failures", "wheel"])
    target = package["target"]
    _, options = material.inventory(package["files"])
    need(target is None or target in options)
    need(selected is None or selected in options)
    need(HASH.fullmatch(result["answers"]))
    expected = (
        pin["current"] if not selected else pin["alternatives"][sorted(options).index(selected)]
    )
    exact([result["wheel"], result["checks"]], [expected["wheel"], 18])
    if target == selected:
        exact(result, expected)
    else:
        # The old and requested answers differ only on the boundary input.
        # A wrong target misses that test and breaks the other command.
        exact(result["failures"], int(bool(target)) + int(bool(selected)))
        need(result["answers"] != expected["answers"])
    return result["failures"] == 0


def order(book, memos):
    """Anonymous handles are fresh per pass and never passed to a participant."""
    exact(len(book), len(memos))
    need(all(isinstance(t, str) and HASH.fullmatch(t) for t in book))
    exact(len(set(book)), len(book))
    return sorted(zip(book, memos, strict=True), key=lambda pair: pair[0])


def judge(directory_path, rows, pins, stamp, *, first=None, create=False):
    """A closed grade can only be verified. Incomplete grades never replace a row."""
    directory(directory_path)
    reverse = first is not None
    base = dict(grade=version(), runs=digest(stamp), first=first, reverse=reverse)
    name = directory_path / "lot"
    if not name.exists():
        need(create and not list(directory_path.iterdir()))
        book = [secrets.token_hex(32) for _ in rows]
        save(name, common.attested("p24-lot", dict(**base, book=book)))
    lot = load(name, private=True)
    info = common.attest("p24-lot", lot)
    handles = info["book"]
    exact(info, dict(**base, book=handles))
    items = order(handles, rows)
    location = directory_path / "close"
    closed = location.exists()
    results = {}
    for n, (token, row) in enumerate(items, 1):
        target = directory_path / token
        package = packet_for(pins, row)
        key = dict(lot=digest(lot), token=token, inputs=digest(package))
        if not target.exists():
            need(create and not closed, "INCOMPLETE")
            result = material.installed(**package, reverse=reverse)
            save(target, common.attested("p24-grade", dict(**key, result=result)))
            if n % 8 == 0:
                print("GRADED", n, flush=True)
        evidence = load(target, private=True)
        data = common.attest("p24-grade", evidence)
        result = data["result"]
        exact(data, dict(**key, result=result))
        selected = row["payload"]["info"]["selected"]
        validate_result(pins[str(row["cell"]["project"])], package, selected, result)
        results[token] = dict(seal=digest(evidence), result=result)
    closing = dict(**base, lot=digest(lot), evidence=digest(results))
    if not closed:
        need(create)
        save(location, common.attested("p24-grades", closing))
    closed_note = load(location, private=True)
    exact(common.attest("p24-grades", closed_note), closing)
    exact(sorted(f.name for f in directory_path.iterdir()), sorted(["lot", "close", *handles]))
    return digest(closed_note), handles, [results[h]["result"] for h in handles]


def compare_passes(one, two):
    first, ids, a = one
    second, again, b = two
    need(first != second and set(ids).isdisjoint(again))
    exact(len(ids), len(again))
    need(
        len(ids) > 1
        and sorted(range(len(ids)), key=ids.__getitem__)
        != sorted(range(len(again)), key=again.__getitem__)
    )
    exact(a, b, "RECHECK")
    return a


def observation(pins, row, result):
    package = packet_for(pins, row)
    cell = row["cell"]
    payload = row["payload"]
    info = payload["info"]
    selected = info["selected"]
    p, k = cell["project"], cell["kind"]
    accepted = validate_result(pins[str(p)], package, selected, result)
    trace = Trace.model_validate(payload["trace"])
    delta = payload["delta"]
    exact(bool(selected), bool(delta))
    if delta:
        artifact = digest(delta)
        grade = Grade(trace=trace.seal(), artifact=artifact, passed=accepted)
        verified = assess(trace, trace.seal(), artifact, grade=grade)
        exact(verified.accepted, accepted)
        exact(verified.edited, bool(info["read"] and selected == info["read"]))
    else:
        exact(payload["head"], payload["commit"])
    subject = assign.data(pins, p, "subjects")
    files = subject["before"] | subject["delta"]
    baseline, _ = choice.decide(
        subject["tasks"][plan.QUERIES.index(k)],
        files[packet.MANIFEST],
        files[choice.CARD],
        None,
    )
    metrics = effect.indicators(
        linked=row["linked"],
        target=package["target"],
        shown=info["shown"],
        opened=info["read"],
        selected=selected,
        baseline=baseline,
        accepted=accepted,
    )
    return dict(
        project=p,
        kind=k,
        reader=cell["reader"],
        reason=info["reason"],
        route=info["route"],
        context=info["context"],
        delivery=payload["snapshot"],
        judgment=digest(result),
        failures=result["failures"],
        **metrics,
        **row["usage"],
    )


def main():
    from . import policy

    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("assess", "repeat", "audit"))
    exact(version(), policy.GRADER)
    pins = assign.pinned()
    stamp, rows = modify.run("edits", audit=True)
    one = judge(Path("/grade"), rows, pins, stamp, create=mode == "assess")
    print("FIRST", one[0], flush=True)
    if mode == "assess":
        return
    two = judge(Path("/repeat"), rows, pins, stamp, first=one[0], create=mode == "repeat")
    results = compare_passes(one, two)
    print("SECOND", two[0], flush=True)
    if mode == "repeat":
        return
    public = [
        observation(pins, row, outcome) for row, outcome in zip(rows, results, strict=True)
    ]
    totals = effect.summarize(public)
    exact(totals["usage"]["shadow_nusd"], stamp["shadow"])
    exact(version(), policy.GRADER)
    note = dict(
        grade=policy.GRADER,
        runs=stamp,
        applications=assign.APPLICATIONS,
        first=one[0],
        second=two[0],
        rows=public,
        summary=totals,
    )
    dest = Path("/report/edits.json")
    if not dest.exists():
        save(dest, common.attested("p24-edits", note))
    proof = load(dest, private=True)
    exact(common.attest("p24-edits", proof), note)
    print("AUDITED", len(rows), digest(proof), flush=True)


if __name__ == "__main__":
    common.run(main)
