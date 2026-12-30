"""One disposable process per role with the extra wheel sources and read-only roles only."""

import sys

from cloud.codex.p15b.common import PATH
from cloud.codex.p21.core import exact, need
from cloud.codex.p22 import reap
from cloud.codex.p23 import common

from .. import install
from .. import lab as fixture

NAMESPACE = "cloud.codex.p24.follow."


def configure():
    """Keep the original namespaces, wheel verification and process supervision."""
    exact(install.PACKAGES, ("cairn", "cairn_continuity", "cairn_navigation"))
    exact(fixture.HERE, "cloud.codex.p24.")
    install.PACKAGES = (*install.PACKAGES, "cairn_reports")
    fixture.HERE = NAMESPACE
    fixture.CLIENTS = {"report": "observe", "history": "observe"}
    fixture.ALLOWED = {name: "run" for name in ("smoke", "cases", "history")}


def main():
    configure()
    mode, *args = sys.argv[1:]
    if mode == "supervise":
        return reap.run(
            [sys.executable, "-B", "-m", NAMESPACE + "lab", "relay", *args], {"PATH": PATH}
        )
    if mode == "relay":
        common.run(lambda: fixture.relay(args))
    else:
        need(len(args) == 1 and args[0] in fixture.CLIENTS)
        fixture.isolated(lambda: {"build": fixture.build, "use": fixture.use}[mode](*args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
