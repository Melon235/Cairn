"""Public regression examples, unrelated to the private trial answers."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from cairn.binding import bind
from cairn.git import git
from cairn.safety import canonical, sha

from .dsh_product_case import module

CORE = b"""def add(count, step=1):
    return count + step
"""
TEST = b"""from counter import add

def test_increment():
    assert add(2, 4) == 6
"""
OLD = b"""import json, sys
from pathlib import Path
for line in sys.stdin:
    request = json.loads(line)
    backup = Path("saved.txt")
    store = Path("counter.txt")
    if "seed" in request:
        n = request["seed"]
        store.write_text(str(n))
        backup.write_text(store.read_text())
        print(json.dumps({"seeded": n}))
    else:
        store.write_text(backup.read_text())
        print(json.dumps({"restored": int(store.read_text())}))
"""
ENTRY = b"""import json, sys
from pathlib import Path
from counter import add
store = Path("counter.json")
legacy = Path("counter.txt")
for line in sys.stdin:
    request = json.loads(line)
    if store.exists():
        count = json.loads(store.read_text())["count"]
    elif legacy.exists():
        count = int(legacy.read_text())
    else:
        count = 0
    count = add(count, request.get("step", 1))
    store.write_text(json.dumps({"count": count}))
    print(json.dumps({"count": count}))
"""
VERSIONS = {
    "drops-flag": ENTRY.replace(b'add(count, request.get("step", 1))', b"add(count)"),
    "loses-old": ENTRY.replace(b"count = int(legacy.read_text())", b"count = 0"),
    "no-save": ENTRY.replace(b"store.write_text", b"str"),
    "bad-backup": ENTRY.replace(
        b"    print(", b'    Path("saved.txt").write_text("5")\n    print('
    ),
    "complete": ENTRY,
}


def batch(key, request, expected, version="current"):
    return dict(version=version, examples=[dict(key=key, request=request, expected=expected)])


@pytest.fixture
def app(repo, tmp_path):
    files = {
        "__main__.py": OLD,
        "counter.py": CORE,
        "tests/public/test_counter.py": TEST,
    }
    for name, data in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Initial release")
    old = git(repo, "rev-parse", "HEAD").decode().strip()
    cfg = tmp_path / "binding"
    bound = bind(cfg, tmp_path / "data", repo, "shop", "dev")
    policy = tmp_path / "policy"
    policy.write_bytes(
        canonical(
            dict(
                schema=1,
                project_id="shop",
                workspace_id="dev",
                package_roots=["__main__.py", "counter.py"],
                modules=[
                    module(
                        "increment",
                        ["counter.py"],
                        "tests/public/test_counter.py",
                        "test_increment",
                        TEST,
                    )
                ],
                examples=[dict(key="first", request={}, expected={"count": 1})],
            )
        )
    )
    policy.chmod(0o600)
    plan = dict(
        schema=1,
        policy_sha256=sha(policy.read_bytes()),
        previous_commit=old,
        scenarios=[
            dict(key="option", batches=[batch("explicit", {"step": 4}, {"count": 4})]),
            dict(
                key="upgrade",
                batches=[
                    batch("seed", {"seed": 7}, {"seeded": 7}, "previous"),
                    batch("migrate", {}, {"count": 8}),
                    batch("restart", {}, {"count": 9}),
                ],
            ),
            dict(
                key="rollback",
                rollback=True,
                batches=[
                    batch("backup", {"seed": 0}, {"seeded": 0}, "previous"),
                    batch("write", {}, {"count": 1}),
                    batch("restore", {"restore": True}, {"restored": 0}, "previous"),
                ],
            ),
        ],
    )
    return bound, cfg, policy, plan


@pytest.mark.parametrize("version", VERSIONS)
def test_minimum_and_stateless_example_alone_are_insufficient(app, version):
    bound, cfg, policy, plan = app
    (bound.repo / "__main__.py").write_bytes(VERSIONS[version])
    before = bound.store.head()
    result = subprocess.run(
        [
            Path(sys.executable).with_name("cairn"),
            "--config",
            cfg,
            "dsh-release",
            "--policy",
            policy,
            "--policy-sha256",
            plan["policy_sha256"],
        ],
        cwd=bound.repo,
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    row = json.loads(result.stdout)
    assert row["modules"][0]["status"] == row["product"]["status"] == "PASSED"
    assert before == bound.store.head()
    print("BASELINE", version, row["disposition"])


def check(app, expected=None):
    bound, cfg, policy, plan = app
    path = policy.with_name("plan")
    path.write_bytes(canonical(plan))
    path.chmod(0o600)
    return subprocess.run(
        [
            sys.executable,
            "-IBm",
            "cairn.acceptance",
            "--config",
            cfg,
            "--policy",
            policy,
            "--plan",
            path,
            "--plan-sha256",
            expected or sha(path.read_bytes()),
        ],
        cwd=bound.repo,
        capture_output=True,
        timeout=130,
    )


@pytest.mark.parametrize(
    ("version", "failures"),
    [
        ("drops-flag", ["explicit"]),
        ("loses-old", ["migrate", "restart"]),
        ("no-save", ["restart"]),
        ("bad-backup", ["restore"]),
        ("complete", []),
    ],
)
def test_installed_acceptance_requires_options_migration_and_restart(app, version, failures):
    bound, _, _, plan = app
    (bound.repo / "__main__.py").write_bytes(VERSIONS[version])
    before = bound.store.head()
    result = check(app)
    assert result.returncode == (2 if failures else 0), result.stderr
    row = json.loads(result.stdout)
    assert row["disposition"] == ("BLOCKED" if failures else "PASSED")
    assert row["product"]["status"] == "PASSED"
    assert row["previous_commit"] == plan["previous_commit"]
    assert row["plan_sha256"] == sha(canonical(plan))
    assert row["previous_sha256"] != row["artifact_sha256"]
    assert [e for s in row["scenarios"] for e in s["failed"]] == failures
    assert [s["checked"] for s in row["scenarios"]] == [1, 3, 3]
    assert b'"count"' not in result.stdout and b'"seeded"' not in result.stdout
    assert before == bound.store.head()
    print("SCENARIOS", version, row["disposition"], failures)


def test_pins_required_before_execution(app):
    bound, _, policy, plan = app
    before = bound.store.head()
    result = check(app, "0" * 64)
    assert result.returncode == 1 and not result.stdout
    assert json.loads(result.stderr)["error_code"] == "REVISION_CONFLICT"
    policy.write_bytes(policy.read_bytes() + b"\n")
    result = check(app)
    assert result.returncode == 1 and not result.stdout
    assert json.loads(result.stderr)["error_code"] == "REVISION_CONFLICT"
    assert plan["policy_sha256"] != sha(policy.read_bytes())
    assert before == bound.store.head()


def test_failed_base_cannot_be_promoted_by_the_extra_checks(app):
    bound = app[0]
    (bound.repo / "__main__.py").write_bytes(ENTRY)
    (bound.repo / "counter.py").write_text("def add(count, step=1): return 1\n")
    result = check(app)
    assert result.returncode == 2
    row = json.loads(result.stdout)
    assert row["modules"][0]["status"] == "FAILED"
    assert row["disposition"] == "BLOCKED" and not row["scenarios"]


def test_tampered_plan_during_scenario_invalidates_report(app, monkeypatch):
    from cairn import acceptance
    from cairn.errors import CairnError

    bound, _, policy, plan = app
    path = policy.with_name("plan")
    path.write_bytes(canonical(plan))
    path.chmod(0o600)
    (bound.repo / "__main__.py").write_bytes(ENTRY)
    monkeypatch.chdir(bound.repo)
    original = acceptance._check

    def changing(*args):
        row = original(*args)
        path.write_bytes(path.read_bytes() + b"\n")
        return row

    monkeypatch.setattr(acceptance, "_check", changing)
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        acceptance.assess(bound, policy, path, sha(path.read_bytes()))
