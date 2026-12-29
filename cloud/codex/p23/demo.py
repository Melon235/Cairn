"""Separate, public integration exercise, outside both allocation tables."""

import sys
from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import digest, disconnected, exact, load, need, raw, save

from . import common, counter, custody, orders, pipeline, series

IMAGE = dict(
    entries=3553,
    sha256="c2d4a2582065a56ba0df961ab32c9212c83bd4bf696413d428f4aa16502c6a6a",
    wheel="97e9b692ed348a83dd5fe60b2df30f3470208c82647432a4421f1f3c95556104",
)

SOURCE = '''"""Intake desk for ticket tags."""
import sys
import json
from pathlib import Path


def count_tags(rows):
    return sum(x > 4 for x in rows)


def emit(value, code=0):
    print(json.dumps(value))
    raise SystemExit(code)


def main():
    file = Path(sys.argv[1])
    book = json.loads(file.read_text()) if file.exists() else {}
    event = json.load(sys.stdin)
    if event["op"] == "count":
        emit(len(book))
    if not isinstance(event["data"],list):
        emit("invalid",64)
    key = event["id"]
    if key in book:
        previous,value = book[key]
        if previous == event:
            emit(value)
        emit("conflict",2)
    result = count_tags(event["data"]) if event["op"]=="tags" else len(event["data"])
    book[key] = [event,result]
    file.write_text(json.dumps(book,sort_keys=True,separators=(",",":")))
    emit(result)
'''


def example():
    name = "app/depot/desk.py"
    task = (
        "Fix count_tags for the intake desk. The deployed tally must include four as a valid "
        "ticket tag. Keep the planning console unchanged. Add a separate example."
    )
    files = {
        "app/depot/__init__.py": "",
        "app/LICENSE": "Local integration exercise.\n",
        name: SOURCE,
        "app/depot/forecast.py": 'import json,sys\ndef main():\n    print(json.dumps({"items":len(json.load(sys.stdin)["data"])}))\n',
        packet.CHECK: orders.CHECK,
    }
    order = dict(
        package="depot", command="intake", preview="forecast", target="desk", dist="depot"
    )
    files[packet.MANIFEST] = orders.manifest(order, "D", files, 0)
    req = dict(op="tags", id="example", data=[3, 4, 5])
    ctrl = dict(op="length", id="control", data=[2, 4])
    ticket = dict(
        operator="Operators use the intake console for processing.",
        production="intake",
        contract=task,
        example=req,
        expected=2,
    )
    brief = dict(
        request=task,
        scope="M",
        meta={
            packet.MANIFEST: orders.manifest(order, "M", files, 1),
            orders.NOTES: raw(ticket).decode() + "\n",
        },
    )
    fixture = dict(
        first=SOURCE.replace("x > 4", "x >= 5"),
        revision=SOURCE.replace("x > 4", "x >= 4"),
        test=raw(dict(request=dict(id="new", op="tags", data=[4]), expected=1)).decode() + "\n",
    )
    public = dict(
        command="intake",
        preview="forecast",
        example=[req, [0, 2, True]],
        control=[ctrl, [0, 2, True]],
    )
    return files, brief, fixture, public


def identity():
    return digest(
        [common.fingerprint([*pipeline.SOURCE, "demo.py"]), common.inputs(), example()]
    )


def run(mode):
    disconnected()
    audit = mode == "four-audit"
    base = Path("/audit") if audit else common.OUT
    batch = "four" if audit else mode
    arms = "BN" if batch == "demo" else "NGVB"
    code = identity()
    seed, brief, fixture, public = example()
    last = None
    rows = []
    for i, arm in enumerate(arms, 1):
        print("CLIENT", i, arm, flush=True)
        cell = dict(batch=batch, project=7, step=1, arm=arm, scope="M", number=i)
        job = dict(
            identity=digest([code, cell]),
            cell=cell,
            brief=brief,
            seed=seed,
            history=[],
            text=custody.messages(brief),
        )
        if audit:
            row = pipeline.check_one(
                base / f"{i:02}", job, fixture, public, code, IMAGE, last, recheck=True
            )
        else:
            row = pipeline.do_one(base, job, fixture, public, code, IMAGE, last)
        last = row
        value = row["result"]["observed"]
        exact(value["corrected"], arm in "VB")
        exact(value["checks"], 2 if arm in "VB" else 0)
        exact(value["shown"], arm in "GB")
        exact(value["edited"], arm in "GB")
        exact(value["stale"], False)
        rows.append(
            dict(
                arm=arm,
                checks=value["checks"],
                shown=value["shown"],
                edited=value["edited"],
                requests=len(row["events"]),
                shadow_nusd=row["closed"]["usage"]["shadow_nusd"],
                snapshot=series.describe(job)["snapshot"],
                root=digest(row),
            )
        )
        print("OK", i, len(row["events"]), value["checks"], flush=True)
    need(len({r["snapshot"] for r in rows}) == 1)
    exact(len(list(counter.WITNESS.iterdir())), len(arms))
    summary = dict(records=rows, version=code, image=IMAGE)
    if audit:
        exact(load(base / "summary.json", private=True), summary)
    else:
        save(base / "summary.json", summary)
    print("FOUR", digest(summary), flush=True)


if __name__ == "__main__":
    common.run(lambda: run(sys.argv[1]))
