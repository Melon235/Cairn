"""Post-hoc packaging-policy check on sealed C drafts. No new responses or model claims."""

import sys
import tempfile
import tomllib
from contextlib import nullcontext
from pathlib import Path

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

from . import acceptance, checks, design, factors, lab, release

DESTINATION = Path("/routing")
RESULT = "routing.json"
FIELDS = ("local", "examples", "behavior", "accepted", "failed")


def version():
    return digest(
        [
            release.version(),
            {name: sha(file(lab.HERE / name)) for name in ("routing.py", "routing.sh")},
        ]
    )


def entry(files):
    """Deliberately restricted to this fixture's published, static single-module packages."""
    data = files[packet.MANIFEST].encode()
    need(len(data) <= 4096)
    parsed = tomllib.loads(data.decode())
    (script,) = parsed["project"]["scripts"].items()
    name, target = script
    need(name in design.NAMES)
    exact(target, name + ":main")
    exact(parsed["tool"]["setuptools"]["py-modules"], [name])
    # Do not execute a build hook or try to interpret other package formats.
    need(data == packet.manifest(dict(app=name, dependency=None), 2))
    return design.path(name)


def relocate(files, edit):
    """Change only the destination of a known transformation when source bodies match."""
    (old,) = set(edit) - {packet.SPECIMEN}
    allowed = {design.path(key): key for key in design.NAMES}
    need(old in allowed)
    new = entry(files)

    def split(path, source):
        marker, sep, body = source.partition("\n")
        need(sep and marker == "# Service " + allowed[path])
        return marker + sep, body

    prefix, former = split(old, files[old])
    replacement, same = split(new, files[new])
    exact(former, same, "INCOMPARABLE_SOURCES")
    exact(former, design.template())
    marker, body = split(old, edit[old])
    exact(prefix, marker)
    need(body != former)
    return {new: replacement + body, packet.SPECIMEN: edit[packet.SPECIMEN]}


def both(n, content):
    # Validate the original and the candidate separately. No gold test, primary, prior
    # chosen path or expected rule enters entry(). All decisions precede either build.
    p = checks.validate(n, content)
    sources = design.inputs(n)
    routed = relocate(sources, content)
    path = checks.validate(n, routed)
    exact(
        checks.expected_probe(n, content)["receipt"],
        checks.expected_probe(n, routed)["receipt"],
    )
    exact(relocate(sources, routed), routed)
    return routed, p != path


def verdict(grade):
    exact(sorted(grade), sorted(FIELDS))
    for k in FIELDS[:-1]:
        need(type(grade[k]) is int and grade[k] in (0, 1))
    for k, v in grade["failed"].items():
        need(k in acceptance.COUNTS and type(v) is int and 0 < v <= acceptance.COUNTS[k])
    exact(grade["behavior"], int(not grade["failed"]))
    exact(grade["accepted"], int(all(grade[key] for key in FIELDS[:3])))


def at(delivery):
    return {key: delivery[key] for key in FIELDS}


def describe(actions, outcomes, rows):
    """Account for the old and stronger baselines on the exact same blocks."""
    design.verify_order([(r["block"], r["arm"]) for r in rows])
    for row, action, delivery in zip(rows, actions, outcomes, strict=True):
        exact(
            sorted(row),
            sorted(["block", "arm", "material", "redirected", "original", "manifest"]),
        )
        n, a = row["block"], row["arm"]
        for key in ("arm", "block", "material"):
            exact(row[key], action[key])
            exact(row[key], delivery[key])
        exact(row["material"], design.material(n))
        need(type(action["target"]) is int and action["target"] in (0, 1))
        exact(row["redirected"], int(not action["target"]))
        need(type(action["corrected"]) is int and action["corrected"] in (0, 1))
        need(type(row["original"]) is list and type(row["manifest"]) is list)
        exact(len(row["original"]), 1 + action["corrected"])
        exact(row["original"][-1], at(delivery))
        for i, (before, after) in enumerate(zip(row["original"], row["manifest"], strict=True)):
            verdict(before)
            verdict(after)
            exact(before["local"], action["local_before" if i == 0 else "local_after"])
            exact(after["local"], before["local"])
            if not row["redirected"]:
                exact(after, before)
        if action["corrected"]:
            need(a in "VB" and not action["local_before"] and action["local_after"])

    def score(key, position):
        return design.rollup(
            [dict(r, passed=r[key][position]["accepted"]) for r in rows], "passed"
        )

    def totals(key):
        drafts = [g for row in rows for g in row[key]]
        drafts_ok = sum(g["local"] for g in drafts)
        end = [r[key][-1] for r in rows]
        revised = [r[key] for r in rows if len(r[key]) == 2]
        return dict(
            drafts=len(drafts),
            local=drafts_ok,
            local_without_example=sum(g["local"] and not g["examples"] for g in drafts),
            final_local_without_acceptance=sum(g["local"] and not g["accepted"] for g in end),
            verified_without_acceptance=sum(
                r["arm"] in "VB" and g["local"] and not g["accepted"]
                for r, g in zip(rows, end, strict=True)
            ),
            corrected=len(revised),
            corrected_and_accepted=sum(
                not first["accepted"] and last["accepted"] for first, last in revised
            ),
            initial=score(key, 0),
            final=score(key, -1),
        )

    changed = {}
    for arm in design.ARMS:
        subset = [r for r in rows if r["arm"] == arm]
        diff = [r["manifest"][-1]["accepted"] - r["original"][-1]["accepted"] for r in subset]
        changed[arm] = dict(
            redirected=sum(r["redirected"] for r in subset),
            gained=diff.count(1),
            lost=diff.count(-1),
            unchanged=diff.count(0),
        )
    return dict(
        original=totals("original"),
        manifest=totals("manifest"),
        changes=changed,
        extra_clients=0,
        extra_independent_blocks=0,
        post_hoc=True,
    )


def reconstructed(actions, outcomes, data):
    exact(data["code"], version())
    exact(actions["evidence"]["version"], factors.version())
    exact(outcomes["code"], release.version())
    exact(actions["results"], factors.summary(actions["rows"]))
    exact(
        outcomes["results"],
        release.summarize(actions["rows"], outcomes["rows"], outcomes["controls"]),
    )
    exact(data["incoming"], [digest(actions), digest(outcomes)])
    exact(outcomes["incoming"], digest(actions))
    need(HASH.fullmatch(data["chain"]))
    result = describe(actions["rows"], outcomes["rows"], data["rows"])
    exact(result, data["results"])
    return result


def schedule(actions, records):
    """Precompute every alternate delivery. Each original final grade is reused from D."""
    items = []
    for i, (r, rec) in enumerate(zip(actions, records, strict=True)):
        n = r["block"]
        attempts = rec["responses"]
        exact(len(attempts), 1 + r["corrected"])
        for j, attempt in enumerate(attempts):
            content = attempt["content"]
            other, different = both(n, content)
            exact(int(different), 1 - r["target"])
            if j < len(attempts) - 1:
                items.append((i, n, j, "original", content))
            items.append((i, n, j, "manifest", other))
    return items


def process(mode):
    need(mode in ("grade", "audit", "rebuild"))
    folder = DESTINATION
    directory(folder)
    capture = mode == "grade"
    rebuild = mode == "rebuild"
    release.process("audit")
    actions = load(lab.HERE / factors.RESULT)
    deliveries = load(lab.HERE / release.RESULT)
    exact(actions, load(lab.HERE / ("repair-" + factors.RESULT)))
    exact(deliveries, load(lab.HERE / ("repair-" + release.RESULT)))
    before, records, evidence = factors.load_chain(release.INCOMING)
    exact([before, evidence], [actions["rows"], actions["evidence"]])
    rows = []
    for r in before:
        row = {k: r[k] for k in ("block", "arm", "material")}
        rows.append(dict(row, redirected=1 - r["target"], original=[], manifest=[]))
    items = schedule(before, records)
    code = version()
    incoming = [digest(actions), digest(deliveries)]
    chain = digest([code, incoming, [(i, n, j, key, digest(c)) for i, n, j, key, c in items]])
    files = [f"{k:02d}.json" for k in range(1, len(items) + 1)] + [RESULT]
    listed = sorted(p.name for p in folder.iterdir())
    exact(listed, files[: len(listed)])
    ctx = tempfile.TemporaryDirectory(dir="/tmp") if capture or rebuild else nullcontext()
    with ctx as tmp:
        prior = acceptance.build_legacy(Path(tmp)) if tmp else None
        for index, (i, n, j, key, content) in enumerate(items):
            destination = folder / files[index]
            meta = dict(
                previous=chain, member=i + 1, attempt=j + 1, kind=key, artifact=digest(content)
            )
            if capture and not destination.exists():
                trial = acceptance.execute(n, content, prior)
                exact(version(), code)
                save(destination, dict(meta, data=trial))
            record = load(destination, private=True)
            data = record["data"]
            exact(record, dict(meta, data=data))
            chain = digest(record)
            if rebuild:
                exact(acceptance.execute(n, content, prior), data, "PACKAGE_DRIFT")
            current = rows[i]
            exact(len(current[key]), j)
            grade = release.verify(n, content, data)
            exact(grade["local"], int(checks.expected_probe(n, content)["passed"]))
            current[key].append(grade)
            if key == "manifest" and not current["redirected"] and j == before[i]["corrected"]:
                number = len(acceptance.CONTROLS) + i + 1
                final = load(release.ARCHIVE / f"{number:02d}.json", private=True)
                exact(data, final["data"], "UNCHANGED_REBUILD")
            if capture or rebuild:
                print("PACKAGE", index + 1, chain[:12], flush=True)
    for row, d in zip(rows, deliveries["rows"], strict=True):
        row["original"].append(at(d))
    result = dict(
        rows=rows,
        code=code,
        incoming=incoming,
        chain=chain,
        results=describe(before, deliveries["rows"], rows),
    )
    reconstructed(actions, deliveries, result)
    if capture and not (folder / RESULT).exists():
        save(folder / RESULT, result)
    exact(sorted(p.name for p in folder.iterdir()), files)
    exact(load(folder / RESULT, private=True), result)
    if not capture:
        exact(load(lab.HERE / RESULT), result)
    print("ROUTING", len(rows), len(items), digest(result), flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    process(mode)


if __name__ == "__main__":
    lab.isolated(main)
