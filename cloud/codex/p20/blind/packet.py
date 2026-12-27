"""One issue, one historical Python subtree. Nothing from the future or the judge."""

import json
import os
import tarfile
from pathlib import PurePosixPath

from cloud.codex.p20.selection import MODULES, digest, require

from .acquire import BASE, LOCK, archive, checksum, load, private, regular

ROOT = BASE / "subject"


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def relative(name):
    p = PurePosixPath(name)
    require(
        not p.is_absolute()
        and p.parts
        and str(p) == name
        and ".." not in p.parts
        and not any(x.lower() == ".git" for x in p.parts)
        and not any(ord(c) < 32 or c in "\\:" for c in name),
        "Unsafe file name",
    )
    return p


def files(path, base, group):
    archive(path, base)
    prefix = "django-" + base + "/"
    wanted = "django/" + group + "/"
    total = 0
    seen = set()
    with tarfile.open(path, "r:gz") as src:
        for item in src:
            if item.isdir():
                continue
            require(item.name.startswith(prefix), "Unexpected archive path")
            name = item.name.removeprefix(prefix)
            if not name.startswith(wanted) or not name.endswith(".py"):
                continue
            relative(name)
            total += item.size
            require(
                item.isfile()
                and 0 <= item.size <= 2 * 1024 * 1024
                and name not in seen
                and total <= 12 * 1024 * 1024
                and len(seen) < 1024,
                "Invalid module inventory",
            )
            seen.add(name)
            yield name, src.extractfile(item).read()


def inventory(tree):
    return digest(encode({k: digest(v) for k, v in tree.items()}))


def capture(i, case):
    base = case["base"]
    path = BASE / "archives" / (base + ".tar.gz")
    known = json.loads(regular(LOCK).read_bytes())
    require(checksum(path) == known[base], "Archive drift")
    group = case["group"]
    require(group in MODULES, "Unexpected module")
    tree = dict(files(path, base, group))
    require(tree and case["target"] in tree, "Absent historical source")
    return {"ordinal": i, "group": group, "task": case["text"], "tree": inventory(tree)}, tree


def check(root):
    require(
        root.resolve() == root
        and sorted(p.name for p in root.iterdir()) == ["code", "request.json"],
        "Unexpected subject materials",
    )
    record = json.loads(regular(root / "request.json").read_bytes())
    require(
        set(record) == {"ordinal", "group", "task", "tree"}
        and record["group"] in MODULES
        and isinstance(record["task"], str)
        and 0 < len(record["task"].encode()) <= 24000
        and type(record["ordinal"]) is int
        and 1 <= record["ordinal"] <= 24,
        "Invalid subject input",
    )
    code = root / "code"
    require(not code.is_symlink() and code.is_dir(), "Unexpected source root")
    seen = {}
    for path in code.rglob("*"):
        require(not path.is_symlink(), "Linked subject entry")
        if path.is_dir():
            continue
        name = str(relative(path.relative_to(code).as_posix()))
        require(
            name.startswith(f"django/{record['group']}/") and name.endswith(".py"),
            "Out of scope",
        )
        seen[name] = regular(path).read_bytes()
    require(seen and inventory(seen) == record["tree"], "Changed historical tree")
    return record, seen


def save(path, raw):
    with path.open("xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fchmod(handle.fileno(), 0o400)
        os.fsync(handle.fileno())
    folder = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def dump(root, record, tree):
    if not root.exists():
        private(root)
        for name, raw in tree.items():
            out = root / "code" / relative(name)
            out.parent.mkdir(parents=True, exist_ok=True)
            save(out, raw)
        save(root / "request.json", encode(record))
    require(check(root) == (record, tree), "Unverified packet")


def draft():
    cases = load(BASE)
    private(ROOT)
    counts = []
    for i, case in enumerate(cases, 1):
        record, tree = capture(i, case)
        dump(ROOT / f"{i:02}", record, tree)
        counts.append(len(tree))
    require(len(list(ROOT.iterdir())) == 24, "Unexpected packets")
    print("READY", len(cases), sum(counts), min(counts), max(counts))
    private(BASE / "predictions")


if __name__ == "__main__":
    os.umask(0o077)
    draft()
