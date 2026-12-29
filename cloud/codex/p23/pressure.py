"""Execute the existing disconnected failure matrix on independent P2.3 storage."""

import sys

from cloud.codex.p20.recovery import artifacts, run
from cloud.codex.p21 import deploy
from cloud.codex.p21.core import disconnected, load, need

from . import common


def workspace():
    (folder,) = artifacts.BASE.glob("check.*")
    return folder


def verify(base):
    rows = {k: load(base / f"{k}.json", private=True) for k in deploy.MODES}
    need(len(list(base.iterdir())) == len(rows))
    return deploy.verify(rows)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    work = workspace()
    if mode == "controls":
        run.preflight(work)
        print("CONTROLS", verify(common.OUT), flush=True)
        return
    need(mode in deploy.MODES)
    sys.argv.append(str(work))
    deploy.main()


if __name__ == "__main__":
    common.run(main)
