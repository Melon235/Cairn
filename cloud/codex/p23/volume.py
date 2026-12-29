"""Transport contract shared by a trusted controller and an offline Linux guest."""

import json
import re
import zlib
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from cairn.safety import canonical, digest, relative, sha

OFFSET = 52 * 1024 * 1024
MAX = 4 * 1024 * 1024
DOMAIN = "cairn-p23-rehearsal-only"
PURPOSE = "closed-prefix"


def check(ok):
    if not ok:
        raise ValueError("BAD_VOLUME")


def snapshot(files):
    return digest({k: sha(v.encode()) for k, v in files.items()})


def expand(blob):
    check(0 < len(blob) <= MAX)
    stream = zlib.decompressobj()
    data = stream.decompress(blob, MAX + 1)
    check(
        len(data) <= MAX
        and stream.eof
        and not stream.unused_data
        and not stream.unconsumed_tail
    )
    value = json.loads(data)
    check(data == canonical(value))
    return value


def verify(note, anchor, *, materialize=None):
    check(digest(note) == anchor)
    check(set(note) == {"payload", "signature", "public"})
    data = note["payload"]
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(note["public"])).verify(
        bytes.fromhex(note["signature"]), canonical([DOMAIN, PURPOSE, data])
    )
    check(set(data) == {"seeds", "records", "status", "root"})
    rows = data["records"]
    check(data["status"] in ("exercise", "study", "probe"))
    check(len(rows) == (2 if data["status"] == "probe" else 48))
    check(re.fullmatch("[a-f0-9]{64}", data["root"]))
    check(sorted(data["seeds"]) == (["1"] if len(rows) == 2 else ["1", "2", "3", "4"]))
    current = {}
    events = []
    for i, row in enumerate(rows, 1):
        check(
            set(row)
            == {
                "cell",
                "start",
                "end",
                "brief",
                "commit",
                "base",
                "delta",
                "passed",
                "closed",
                "grade",
            }
        )
        check(type(row["passed"]) is bool)
        for name in ("grade", "closed", "start", "end"):
            check(re.fullmatch("[a-f0-9]{64}", row[name]))
        for name in ("commit", "base"):
            check(re.fullmatch("[a-f0-9]{40}", row[name]))
        check(row["commit"] != row["base"])
        cell = row["cell"]
        check(cell["batch"] == "study" and cell["number"] == i and type(cell["number"]) is int)
        check(type(cell["step"]) is int and type(cell["project"]) is int)
        check(cell["step"] == 1 + (i - 1) // 16 and cell["project"] == 1 + ((i - 1) % 16) // 4)
        order = ("NGBV", "GVNB", "VBGN", "BNVG")[(cell["project"] + cell["step"] - 2) % 4]
        check(cell["arm"] == order[(i - 1) % 4])
        check(
            cell["scope"]
            == ("DMMD", "MDDM", "DMDM", "MDMD")[cell["project"] - 1][cell["step"] - 1]
        )
        line = f"p{cell['project']}{cell['arm'].lower()}"
        if cell["step"] == 1:
            check(line not in current)
            current[line] = data["seeds"][str(cell["project"])].copy()
        files = current[line]
        check(set(row["brief"]["meta"]) == {"app/pyproject.toml", "check/ticket.json"})
        files.update(row["brief"]["meta"])
        check(snapshot(files) == row["start"])
        delta = row["delta"]
        check(len(delta) == 2 and "check/example.json" in delta)
        (path,) = [p for p in delta if p != "check/example.json"]
        check(path in files and path.endswith(".py") and path.startswith("app/"))
        files.update(delta)
        check(snapshot(files) == row["end"])
        events.append(digest(row))
    check(len({r["closed"] for r in rows}) == len(set(events)) == len(rows))
    for name, files in current.items():
        for p, v in files.items():
            check(relative(p) == p and p.startswith(("app/", "check/")) and type(v) is str)
            if materialize:
                path = Path(materialize) / name / p
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open("xb") as out:
                    out.write(v.encode())
                check(path.read_bytes() == v.encode())
    trees = {k: snapshot(v) for k, v in current.items()}
    return dict(entries=events, trees=trees, root=data["root"], count=len(rows))


def outbound(note):
    # Return just the received signed rows and manifest. The immutable upstream
    # source libraries on each side were independently qualified beforehand.
    return dict(
        records=note["payload"]["records"],
        root=note["payload"]["root"],
        signer=note["public"],
        signature=note["signature"],
        status=note["payload"]["status"],
    )


def reopen(parcel, seeds):
    return dict(
        payload=dict(
            records=parcel["records"], root=parcel["root"], seeds=seeds, status=parcel["status"]
        ),
        public=parcel["signer"],
        signature=parcel["signature"],
    )
