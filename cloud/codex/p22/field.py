"""Observe in order. No labels, archives, target names or earlier feedback in the worker."""

import base64
import fcntl
import os
import sys
from pathlib import Path

from cloud.codex.p15b.common import MAX_FRAME, send
from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import packet
from cloud.codex.p20.follow import run as prior
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    raw,
    save,
    sha,
    sync,
)

from . import lab, materials, replay, selection

INPUTS = "8fbd61d6264ac05a772e8394d14e57c4aafc2c90a2eba65a35e173b397686ce2"
SUBJECTS = Path("/subjects")
OUTPUT = Path("/output")
METHODS = ("guided", "strict", "report", "candidate")
CASES = tuple(range(1, 31))
STATES = {"OK", "QUESTION", "INDEX", "CLIENT", "SNAPSHOT", "BLOCKED", "INTERRUPTED", "INFRA"}
PAGE_STATES = STATES | {
    "BINDING",
    "REQUEST",
    "RETRIEVAL",
    "COMPARISON",
    "INSTALL",
    "LOOPBACK",
    "TOOLS",
    "PROJECTION",
    "DETAIL",
    "OPEN",
    "FINALIZE",
    "TRACE",
}
ROUTES = {"SYMBOL", "DIRECT", "MATCH", "ABSENT", "AMBIGUOUS", "ENTRY", "REPORT"}


def version():
    return digest(
        [
            replay.identity(),
            prior.identity(),
            selection.PLAN,
            INPUTS,
            {
                n: sha(file(lab.HERE / n))
                for n in (
                    "historical.py",
                    "field.py",
                    "selection.py",
                    "materials.py",
                    "archives.json",
                )
            },
        ]
    )


def subject(folder, n, *, tree=None, django_count=12):
    directory(folder)
    data = load(folder / "request.json", private=True)
    exact(sorted(data), ["ordinal", "project", "task", "tree"])
    exact(data["ordinal"], n)
    project = data["project"]
    if n <= django_count:
        exact(project, selection.DJ)
    else:
        need(project in confirm.ROOTS)
    scope = "django" if project == selection.DJ else confirm.ROOTS[project].split("/")[0]
    if tree is None:
        prefix = folder / "code"
        directory(prefix)
        tree = {}
        for p in sorted(prefix.rglob("*")):
            need(not p.is_symlink())
            if not p.is_dir():
                name = str(packet.relative(p.relative_to(prefix).as_posix()))
                need(name.startswith(scope + "/") and name.endswith(".py"))
                tree[name] = file(p, private=True, limit=2 * 1024**2)
    exact(packet.inventory(tree), data["tree"])
    materials.check(folder, data, tree)
    need(
        0 < len(tree) <= 4096
        and type(data["task"]) is str
        and len(data["task"].encode()) <= 20000
    )
    return data, tree, scope


def validate(result, question, tree, *, page=False):
    status = result["status"]
    need(status in (PAGE_STATES if page else STATES))
    if status != "OK":
        exact(result, dict(status=status))
        return
    exact(sorted(result), ["row", "status"])
    r = result["row"]
    fields = [*METHODS, "arm", "input", "route", "shown", "messages", "detail"]
    if page:
        fields.append("opened")
    exact(sorted(r), sorted(fields))
    exact([r["input"], r["arm"]], [digest(question), "G"])
    need(r["route"] in ROUTES)
    allowed = {sha(p.encode()) for p in tree}
    for method in METHODS:
        info = r[method]
        exact(sorted(info), ["candidates", "size", "view"])
        size = info["size"]
        need(HASH.fullmatch(info["view"]) and type(size) is int and 0 < size <= 3672)
        ids = [key for key, _ in info["candidates"]]
        sizes = [count for _, count in info["candidates"]]
        need(len(ids) == len(set(ids)) <= 8 and set(ids) <= allowed)
        need(all(type(v) is int and v > 0 for v in sizes) and sum(sizes) < size)
    detail = int(bool(r["candidate"]["candidates"]))
    exact([r["messages"], r["detail"]], [1 + (1 + int(page)) * detail, detail])
    if page:
        from . import opening

        opening.validate(r, tree)
    need(type(r["shown"]) is int and detail <= r["shown"] <= 1)


def live(data, tree, scope, *, page=False):
    request = dict(
        task=data["task"],
        tree=packet.inventory(tree),
        scope=scope,
        files={k: base64.b64encode(v).decode("ascii") for k, v in tree.items()},
    )
    need(len(raw(request)) < MAX_FRAME)
    with lab.session("onsite" if page else "historical") as (child, image):
        send(request, child.stdin)
        result = installer.line(child, 900)
        send("NEXT", child.stdin)
        exact(installer.line(child), "SEALED")
    validate(result, data["task"], tree, page=page)
    return dict(observation=result, image=image)


def sealed(path):
    need(path.stat().st_mode & 0o777 == 0o400)
    data = load(path, private=True)
    need(file(path, private=True) == raw(data))
    return data


def commit(path, data):
    save(path, data)
    path.chmod(0o400)
    sync(path.parent)
    exact(sealed(path), data)


def open_chain(folder, *, observe=False):
    directory(folder)
    directory(SUBJECTS)
    labels = [f"{i:02d}" for i in CASES]
    exact(sorted(p.name for p in SUBJECTS.iterdir()), labels)
    inputs = [load(SUBJECTS / name / "request.json", private=True) for name in labels]
    exact(digest(inputs), INPUTS)
    names = (
        ["start.json"]
        + [f"{i:02d}.{s}" for i in CASES for s in ("intent", "json")]
        + ["complete.json"]
    )
    current = {p.name for p in folder.iterdir()}
    need(current == set(names[: len(current)]))
    code = version()
    first = dict(code=code, inputs=INPUTS, sample=selection.PLAN)
    start = folder / "start.json"
    if observe and not start.exists():
        commit(start, first)
    exact(sealed(start), first)
    link = digest(first)
    records = []
    image = None
    for n in CASES:
        info, tree, scope = subject(SUBJECTS / f"{n:02d}", n)
        meta = dict(ordinal=n, material=digest(info), previous=link)
        pending = folder / f"{n:02d}.intent"
        path = folder / f"{n:02d}.json"
        if observe and not path.exists():
            if not pending.exists():
                commit(pending, meta)
                print("READING", n, flush=True)
                try:
                    item = live(info, tree, scope)
                except Exception:
                    item = dict(observation={"status": "INFRA"}, image=None)
            else:
                # Previous attempt may have reached the client. Never issue it again.
                exact(sealed(pending), meta)
                item = dict(observation={"status": "INTERRUPTED"}, image=None)
            exact(version(), code)
            commit(path, dict(entry=item, intent=digest(meta)))
        exact(sealed(pending), meta)
        record = sealed(path)
        item = record["entry"]
        exact(record, dict(entry=item, intent=digest(meta)))
        exact(sorted(item), ["image", "observation"])
        validate(item["observation"], info["task"], tree)
        if item["image"] is None:
            need(item["observation"]["status"] in {"INFRA", "INTERRUPTED"})
        elif image is None:
            image = item["image"]
        else:
            exact(item["image"], image)
        link = digest(record)
        records.append((info, item["observation"]))
        if observe:
            print("SEALED", n, link[:12], flush=True)
    marker = dict(code=code, chain=link, installation=image, count=len(records))
    end = folder / "complete.json"
    if observe and not end.exists():
        commit(end, marker)
    exact(sealed(end), marker)
    exact(sorted(p.name for p in folder.iterdir()), sorted(names))
    return marker, records


def smoke():
    tree = {
        "sample/billing.py": b"def invoice_sum(): return 42\n",
        "sample/debug.py": b"def debug_flag(): return False\n",
    }
    for n, text in enumerate(
        [
            "Find invoice_sum",
            "Invoice total is wrong.\nExample debug_flag=True.",
            "Find absent_code",
            "Invoice total is wrong.\r\nExample debug_flag=True.",
            "Cafe\u0301.\r\nFind invoice_sum",
        ],
        1,
    ):
        obs = live(dict(task=text), tree, "sample")["observation"]
        exact(obs["status"], "OK", "CLIENT_SMOKE")
        print("SMOKE", n, flush=True)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode == "field-smoke":
        return smoke()
    need(mode == "field")
    for path in ("/keys", "/archives", "/audit", "/workspace/cairn-progress"):
        need(not Path(path).exists())
    fd = os.open(OUTPUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        end, _ = open_chain(OUTPUT, observe=True)
        print("FIELD", end["count"], end["chain"], flush=True)
    finally:
        os.close(fd)


if __name__ == "__main__":
    lab.isolated(main)
