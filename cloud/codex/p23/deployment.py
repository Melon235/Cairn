"""Recheck both detached control receipts and the rehearsal-client migration."""

from cloud.codex.p21 import deploy
from cloud.codex.p21.core import digest, directory, exact, load, need

from . import common, counter, fleet, ready, volume


def readiness(note):
    data = common.attest("readiness", note)
    exact(
        data,
        dict(
            image=ready.IMAGE,
            blocked=2,
            created=2,
            aborted=1,
            ready=1,
            openings=1,
            rejected=1,
            cleaned=2,
            published_ports=0,
            provider=0,
            script=common.fingerprint(["ready.py", "ready.sh"]),
        ),
    )
    return data


def controls(values):
    source = deploy.verify(values)
    rows = {k: values[k]["stats"] for k in values if k != "transfer"}
    totals = {k: sum(row[k] for row in rows.values()) for k in rows["cuts"]}
    exact(
        totals,
        dict(arrivals=168, boots=18, frames=1013, denied=86, duplicates=0, reconstructed=168),
    )
    return dict(root=source, totals=totals)


def check_record(mode, folder):
    directory(folder)
    exact(sorted(p.name for p in folder.iterdir()), ["intent", "parcel", "recovery.json"])
    note = load(folder / "recovery.json", private=True)
    row = fleet.validate(note)
    exact(row["mode"], mode)
    exact(
        load(folder / "intent", private=True),
        dict(mode=mode, code=row["code"], manifest=row["manifest"]),
    )
    # Only synthetic seeds are re-created. Actual campaign records are compared
    # separately by book.restore, never reconstructed from expected answers.
    need(mode in ("probe", "rebuild"))
    seeds = fleet.synthetic(mode == "probe")["payload"]
    parcel = load(folder / "parcel", private=True)
    exact(digest(parcel), row["parcel"])
    handoff = volume.reopen(parcel, seeds["seeds"])
    exact(handoff["payload"], seeds)
    manifest, _ = fleet.prepare(handoff)
    exact(digest(manifest), row["manifest"])
    exact(digest(handoff), row["anchor"])
    exact(digest(manifest["reference"]), row["restored"])
    return note


def local(base):
    path = base / "readiness"
    directory(path)
    exact(sorted(s.name for s in path.iterdir()), ["once", "receipt"])
    note = load(path / "receipt", private=True)
    readiness(note)
    exact(
        load(path / "once", private=True),
        dict(fixture="no-client", reserve=counter.guard("practice", 0, 0)),
    )
    return note


def record(base):
    folder = base / "controls"
    directory(folder)
    raw = {k: load(folder / (k + ".json"), private=True) for k in deploy.MODES}
    exact(len(list(folder.iterdir())), len(deploy.MODES))
    controls(raw)
    return raw


def check_pair(first, second):
    one, two = (fleet.validate(n) for n in (first, second))
    exact([one["mode"], two["mode"]], ["probe", "rebuild"])
    need(len(set(one["recovery"]["boots"] + two["recovery"]["boots"])) == 4)
    need(first["public"] != second["public"] and one["anchor"] != two["anchor"])
    return digest([first, second])


def public():
    def get(name):
        return load(common.HERE / (name + ".json"))

    return dict(
        start=readiness(get("readiness")),
        control=controls(get("drills")),
        machines=check_pair(get("probe"), get("rebuild")),
        physical=False,
        external_signer=False,
    )
