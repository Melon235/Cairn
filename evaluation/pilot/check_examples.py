"""Optional, separate checks of the actual historical changes in temporary repositories.

The operator supplies a trusted local AtlasRAG installation. This neither builds
the retrieval corpus nor contributes points to a checklist.
"""

import argparse
import ast
import os
import subprocess
import tempfile
from pathlib import Path

from cairn.git import commit, git

from .history import advance
from .score import ORACLE, verify_origins
from .workload import TASKS

EXAMPLES = {
    8: (
        "deda9190451ad1148e05e34171f3bc50ef80869c",
        [
            "tests/stage10/test_ar5_parent_cache.py",
        ],
    ),
    18: (
        "12bd521700f9ffab91c38d58284e5d1089d36cb4",
        [
            "tests/stage11/test_sse_streaming.py::test_wpc_f02_sse_monitor_lifetime_and_admission_handoff_cancellation",
            "tests/stage11/test_control_operations.py::test_wpc_f04_maintenance_idempotent_cancellation_and_bounded_wait_active",
        ],
    ),
    21: (
        "236a98022585abda47699396c28696b82ff4990e",
        [
            "tests/stage11/test_launcher_lifecycle.py::test_e0_02_receipt_timing_post_release_only_and_lock_semantics",
        ],
    ),
    27: (
        "5e475d0e9f7e34726abc52d3405ef0eb25efb72b",
        [
            "tests/stage4/test_representation.py",
        ],
    ),
}

CHECK = """
import sys
from pathlib import Path

def local(event,args):
    if event=="socket.connect" and isinstance(args[1],tuple) and args[1][0] not in {"::1","127.0.0.1"}:
        raise RuntimeError("Nonlocal endpoint")
sys.addaudithook(local)
src=Path.cwd()/"src"
sys.path[:0]=[str(src),str(Path.cwd()/"tests")]
import pytest, atlasrag
assert Path(atlasrag.__file__).resolve().parent==src/"atlasrag"
raise SystemExit(pytest.main(["-q","--tb=short","-p","no:cacheprovider",*sys.argv[1:]]))
"""


def check_change(repo, n, rev):
    before = TASKS[n - 1]["before"]

    def tree(oid, path):
        return ast.parse(git(repo, "show", oid + ":" + path))

    if n == 18:

        def cancel_body(oid, filename):
            code = tree(oid, "src/atlasrag/server/" + filename)
            helper = next(
                f
                for f in code.body
                if isinstance(f, ast.FunctionDef)
                and f.name.lstrip("_") == "request_cancel_once"
            )
            return [ast.dump(node) for node in helper.body]

        assert cancel_body(before, "service.py") == cancel_body(rev, "cancellation.py")
    if n == 27:
        (path,) = ORACLE[n - 1]["changed"]
        assert ast.dump(tree(before, path)) == ast.dump(tree(rev, path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--python",
        type=Path,
        required=True,
        help="AtlasRAG test environment Python, absolute path",
    )
    args = parser.parse_args()
    if not __debug__ or not args.python.is_absolute() or not args.python.is_file():
        parser.error("Use an absolute trusted interpreter and enable Python assertions.")
    upstream = Path(os.environ["CAIRN_ATLAS_ROOT"]).resolve()
    verify_origins(upstream)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        home = root / "isolated-home"
        home.mkdir()
        repo = root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        env = dict(
            PATH=os.environ["PATH"],
            HOME=str(home),
            LANG="C.UTF-8",
            TMPDIR=str(root),
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            CUDA_VISIBLE_DEVICES="",
        )
        previous = None
        for n, (rev, tests) in EXAMPLES.items():
            assert ORACLE[n - 1]["after"] == rev
            advance(upstream, repo, rev, previous)
            assert commit(repo) == rev
            check_change(repo, n, rev)
            print(f"T{n:02} {rev}", flush=True)
            subprocess.run(
                [args.python, "-I", "-B", "-c", CHECK, *tests],
                cwd=repo,
                env=env,
                check=True,
                timeout=180,
            )
            previous = rev


if __name__ == "__main__":
    main()
