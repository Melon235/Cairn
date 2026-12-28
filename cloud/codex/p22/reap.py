"""Wait for this Linux process's descendants, even if the workspace PID 1 does not."""

import ctypes
import os
import sys

PR_SET_CHILD_SUBREAPER = 36
PR_GET_CHILD_SUBREAPER = 37


def run(argv, env):
    """Call once in a dedicated supervisor. No other children, no user input or shell."""
    libc = ctypes.CDLL(None, use_errno=True)
    flag = ctypes.c_int()
    if (
        libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        or libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(flag), 0, 0, 0)
        or flag.value != 1
    ):
        raise SystemExit("Cannot set child subreaper")
    child = os.posix_spawn(
        argv[0], argv, env, file_actions=[(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0)]
    )
    status, adopted = None, 0
    while True:
        try:
            pid, result = os.waitpid(-1, 0)
        except ChildProcessError:
            break
        if pid == child:
            status = os.waitstatus_to_exitcode(result)
        else:
            adopted += 1
    print("REAPED", adopted, flush=True)
    return 1 if status is None else 128 - status if status < 0 else status


if __name__ == "__main__":
    if sys.argv[1:] != ["public"] or os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit(2)
    runtime = "/opt/codex/runtimes/codex-primary-runtime/dependencies"
    raise SystemExit(
        run(
            ["/usr/bin/bash", "cloud/codex/host.sh", "public"],
            {
                "PATH": f"{runtime}/node/bin:{runtime}/python/bin:/usr/local/bin:/usr/bin:/bin",
                "LANG": "C.UTF-8",
            },
        )
    )
