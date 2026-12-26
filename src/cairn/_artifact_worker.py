"""Installed as a read-only script inside a fresh network-less build sandbox."""

import json
import resource
import subprocess
import sys
import tempfile
from zipfile import ZipFile

LIMIT = 2 * 1024 * 1024


def main() -> None:
    for kind, limit in (
        (resource.RLIMIT_NOFILE, 128),
        (resource.RLIMIT_CPU, 10),
        (resource.RLIMIT_FSIZE, LIMIT),
        (resource.RLIMIT_AS, 512 * 1024 * 1024),
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_NPROC, 64),
    ):
        hard = resource.getrlimit(kind)[1]
        cap = limit if hard == resource.RLIM_INFINITY else min(hard, limit)
        resource.setrlimit(kind, (cap, cap))
    # Only inputs are available here. No expected outputs, test sources or repo.
    # A fresh interpreter per batch shares only this sandbox's temporary state.
    total = 0
    checked: set[str] = set()
    for name, lines in json.load(sys.stdin):
        if name not in ("current", "previous"):
            raise ValueError
        path = "/release/" + name + ".pyz"
        if name not in checked:
            with ZipFile(path) as artifact:
                for member in artifact.namelist():
                    compile(artifact.read(member), member, "exec")
            checked.add(name)
        with tempfile.TemporaryFile() as output:
            subprocess.run(
                [sys.executable, "-ISB", path],
                input=lines.encode(),
                stdout=output,
                stderr=subprocess.DEVNULL,
                env={"HOME": "/tmp", "LANG": "C.UTF-8"},
                check=True,
            )
            total += output.tell()
            if total > LIMIT:
                raise ValueError
            output.seek(0)
            data = output.read(LIMIT + 1)
            if (
                len(data) > LIMIT
                or not data.endswith(b"\n")
                or data.count(b"\n") != lines.count("\n")
            ):
                raise ValueError
            sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
