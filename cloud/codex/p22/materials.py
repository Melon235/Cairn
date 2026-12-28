"""Custodian stage. Public, immutable archives only. No answer is sent to the reader."""

import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

from cloud.codex.p20 import confirm
from cloud.codex.p20.blind import acquire, packet
from cloud.codex.p20.follow.materials import valid
from cloud.codex.p21.core import directory, exact, isolated_main, load, need, put, save, sha

from .selection import DJ, locked

HERE = Path(__file__).resolve().parent
ROOT = Path("/workspace/cairn-progress/P22/P")
PIN = HERE / "archives.json"
PIN_SHA = "8aede8a14f05982d4628b0f3485b3e445d0111a251264e895b6a03c8a8d94632"
LIMIT = acquire.ARCHIVE_LIMIT


def get(project, commit):
    need(project in [DJ, *confirm.ROOTS] and re.fullmatch("[a-f0-9]{40}", commit))
    url = f"https://codeload.github.com/{project}/tar.gz/{commit}"
    request = subprocess.run(
        [
            "/usr/bin/curl",
            "-qsf",
            "--max-time",
            "100",
            "--retry",
            "2",
            "--retry-max-time",
            "220",
            "--proto",
            "=https",
            "--max-filesize",
            str(LIMIT),
            url,
        ],
        env={
            k: v
            for k, v in os.environ.items()
            if k in {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=340,
    )
    need(not request.returncode and 0 < len(request.stdout) <= LIMIT, "DOWNLOAD")
    return request.stdout


def tree(path, project, base, group):
    if project == DJ:
        return dict(packet.files(path, base, group))
    need(project in confirm.ROOTS)
    prefix = project.split("/")[1] + "-" + base + "/"
    values = {}
    total = 0
    with tarfile.open(acquire.regular(path), "r:gz") as archive:
        item = archive.next()
        need(item.isdir() and item.name + "/" == prefix)
        exact(archive.pax_headers.get("comment", base), base)
        for item in archive:
            if item.isdir():
                continue
            need(item.name.startswith(prefix))
            name = item.name.removeprefix(prefix)
            if not valid(name, project):
                continue
            total += item.size
            need(
                item.isfile()
                and name not in values
                and 0 <= item.size <= 2 * 1024**2
                and total <= 32 * 1024**2
                and len(values) < 4096,
                "SOURCE",
            )
            values[name] = archive.extractfile(item).read()
    need(values)
    return values


def check(root, record, files):
    directory(root)
    exact(sorted(t.name for t in root.iterdir()), ["code", "request.json"])
    exact(load(root / "request.json", private=True), record)
    current = {}
    code = root / "code"
    directory(code)
    for p in code.rglob("*"):
        need(not p.is_symlink())
        if p.is_file():
            current[str(packet.relative(str(p.relative_to(code))))] = acquire.checksum(p)
    exact(current, {k: sha(v) for k, v in files.items()})


def prepare(base=acquire.BASE):
    need(__debug__ and len(sys.argv) == 2 and sys.argv[1] in ("fetch", "verify"))
    need(
        not {"GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CAIRN_DSN"}
        & os.environ.keys()
    )
    directory(ROOT)
    rows = locked(base)
    exact(acquire.checksum(PIN), PIN_SHA)
    known = load(PIN)
    creating = sys.argv[1] == "fetch"
    if creating:
        for name in ("archives", "inputs"):
            acquire.private(ROOT / name)
    pins = {}
    files_total = 0
    for i, row in enumerate(rows, 1):
        commit = row["base"]
        repo = row["project"]
        need(re.fullmatch("[0-9a-f]{40}", commit))
        path = ROOT / "archives" / (commit + ".tar.gz")
        if not path.exists() and creating:
            body = get(repo, commit)
            exact(sha(body), known[commit])
            put(path, body)
        pins[commit] = acquire.checksum(path)
        exact(pins[commit], known[commit])
        files = tree(path, repo, commit, row.get("group"))
        record = dict(ordinal=i, project=repo, task=row["text"], tree=packet.inventory(files))
        dest = ROOT / "inputs" / f"{i:02}"
        if creating and not dest.exists():
            dest.mkdir(mode=0o700)
            for name, content in files.items():
                p = dest / "code" / packet.relative(name)
                p.parent.mkdir(parents=True, exist_ok=True)
                put(p, content)
            save(dest / "request.json", record)
        check(dest, record, files)
        print("MATERIAL", i, len(files), flush=True)
        files_total += len(files)
    exact(
        sorted(p.name for p in (ROOT / "inputs").iterdir()), [f"{i:02}" for i in range(1, 31)]
    )
    exact(
        sorted(p.name for p in (ROOT / "archives").iterdir()),
        sorted(k + ".tar.gz" for k in pins),
    )
    exact(pins, known)
    print("PINNED", len(rows), files_total, flush=True)


if __name__ == "__main__":
    isolated_main(prepare)
