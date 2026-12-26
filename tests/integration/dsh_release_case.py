"""Opt-in cold install, rollback and failure drills. Only temporary profiles and bindings."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cairn.code import snapshot
from cairn.safety import canonical, sha

from .dsh_flash_case import assessment_flags, events, local_messages, run_flash, static_policy
from .dsh_probe_case import call, copy_release_sources, inputs, install, start
from .dsh_support import workspace
from .dsh_transport import PLUGIN, settings


def tree(folder):
    return {
        f.relative_to(folder).as_posix(): sha(f.read_bytes())
        for f in folder.rglob("*")
        if f.is_file()
    }


def test_rollback_leaves_old_profile_and_pins_alone(service, repo, tmp_path):
    workspace(service, repo)
    before = snapshot(repo).fingerprint, service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    profiles = tmp_path / "runtime/profiles"
    older = profiles / "previous"
    older.mkdir(parents=True)
    (older / "frozen").write_text("retained")
    previous = tree(older)
    flags = assessment_flags(tmp_path, static_policy(), "assist")
    command = [
        "node",
        PLUGIN / "install.mjs",
        "--env-only",
        "--preset",
        "flash",
        "--cairn",
        Path(sys.executable).with_name("cairn"),
        "--name",
        "candidate",
        *flags,
    ]
    subprocess.run(command, cwd=repo, env=env, capture_output=True, check=True, timeout=15)
    candidate = profiles / "candidate"
    frozen = tree(candidate)
    files = tree(candidate / "node_modules/cairn-dsh")
    assert all(sha((PLUGIN / name).read_bytes()) == value for name, value in files.items())
    duplicate = subprocess.run(command, cwd=repo, env=env, capture_output=True, timeout=15)
    assert duplicate.returncode and tree(candidate) == frozen
    subprocess.run(
        ["node", dsh, "--profile", "candidate", "--dump-config"],
        cwd=repo,
        env=env,
        capture_output=True,
        check=True,
        timeout=15,
    )
    candidate.rename(tmp_path / "removed")
    assert tree(older) == previous and not candidate.exists()
    assert before == (snapshot(repo).fingerprint, service.store.head())


def test_rejected_activation_has_no_transport(service, repo, tmp_path):
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    flags = assessment_flags(tmp_path, static_policy(), "assist")

    def reject_registration(path):
        # Exercise Cordis's non-fatal startup plugin error on a disposable copy only.
        module = path.parent / "node_modules/cairn-dsh/turn-ledger.mjs"
        original = module.read_text()
        updated = original.replace(
            'parameters:{ref:{type:"string",required:true,',
            'parameters:{ref:{type:"string",required:true,pattern:"X",',
        )
        assert original != updated
        module.write_text(updated)

    with local_messages(tmp_path, env, lambda _: ([], "UNEXPECTED")) as wire:
        result = run_flash(
            tmp_path, repo, env, dsh, flags, b"Inspect billing.", patch=reject_registration
        )
    assert result.returncode and not wire and b"FLASH_ACTIVATION_FAILED" in result.stderr


def direct_children(parent):
    """Find the actual runner even on kernels without CONFIG_PROC_CHILDREN."""
    proc = Path("/proc")
    if (proc / "thread-self/children").is_file():
        return (proc / f"{parent}/task/{parent}/children").read_text().split()

    children = []
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            # stat fields 3 and 4 follow the last ')' of the process name.
            fields = (process / "stat").read_bytes().rpartition(b")")[2].split()
        except (FileNotFoundError, ProcessLookupError):
            continue  # The process exited during enumeration.
        if int(fields[1]) == parent:
            children.append(process.name)
    return children


@pytest.mark.parametrize("persistent", [False, True])
def test_cancel_active_runner_reaps_descendants(service, repo, tmp_path, persistent):
    source = b"def test_check():\n    import time\n    time.sleep(60)\n"
    policy, request = inputs(repo, service, source)
    f, h = install(tmp_path, policy)
    plan = call(repo, f, h, "plan", request)["body"]
    job = start(plan, request)
    job["remaining_ms"] = 30000
    payload = canonical(dict(**h, op="probe", body=job, request_id="1" * 32))
    r, w = os.pipe()
    os.write(w, os.urandom(32))
    os.close(w)
    env = dict(
        CAIRN_CONFIG=str(f.parent / "cfg"),
        CAIRN_VERIFICATION_POLICY=str(f),
        CAIRN_HOST_FD="3",
        PATH=os.environ["PATH"],
        CAIRN_DSN=os.environ["CAIRN_DSN"],
        PYTHONDONTWRITEBYTECODE="1",
        CAIRN_BWRAP=os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap"),
        HOME=str(tmp_path),
    )
    command = [
        sys.executable,
        "-I",
        "-c",
        f"import os,sys;os.dup2({r},3);os.execv(sys.argv[1],sys.argv[1:])",
        str(Path(sys.executable).with_name("cairn")),
        "dsh-assess",
        "--host-json",
    ]
    if persistent:
        command.append("--turn-worker")
        payload += b"\n"
    child = subprocess.Popen(
        command,
        cwd=repo,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=(r,),
    )
    os.close(r)
    try:
        child.stdin.write(payload)
        child.stdin.close()
        end = time.monotonic() + 6
        folder = None
        while not folder and time.monotonic() < end:
            for pid in direct_children(child.pid):
                try:
                    args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")
                except FileNotFoundError:
                    continue
                if args[0] == env["CAIRN_BWRAP"].encode() and b"/workspace" in args:
                    folder = Path(args[args.index(b"/workspace") - 1].decode())
                    monitor = pid
                    break
            time.sleep(0.01)
        assert folder and folder.is_dir()
        time.sleep(0.35)
        assert child.poll() is None
        t = time.monotonic()
        child.terminate()
        assert child.wait(timeout=2) == 0
        failure = json.loads(child.stdout.read())
        assert not failure["ok"] and failure["error"]["code"] == "CHECK_INCOMPLETE"
        assert not folder.exists() and not Path(f"/proc/{monitor}").exists()
        assert time.monotonic() - t < 2
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
    assert (
        service.store.head() == request["revision"]
        and snapshot(repo).fingerprint == request["snapshot"]
    )


def test_packaged_interface_example_with_two_real_groups(tmp_path, repo, service):
    """Run the published example against committed sources with no private Git parent."""
    root = PLUGIN.parents[1]
    copy_release_sources(repo)
    before = snapshot(repo).fingerprint, service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    env["CAIRN_BWRAP"] = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    policy = json.loads((root / "examples/dsh/cairn-interface.policy.json").read_bytes())
    proof = tmp_path / "proof"
    proof.mkdir(mode=0o700)
    flags = [*assessment_flags(tmp_path, policy, "assist"), "--evidence-dir", proof]
    selected = []

    def respond(message):
        history = json.dumps(message["messages"], ensure_ascii=False)
        if len(selected) < 2:
            subject = ["TOOLS", "ChangeRequest.model_validate"][len(selected)]
            grant = re.search(r"(V[1-8]-[0-9a-f]{16}) " + re.escape(subject), history)
            assert grant is not None
            selected.append(grant[1])
            return [("cairn_verify", {"ref": grant[1]})], ""
        # Diagnose a slow discovery separately from a changed interface.
        # Only expose timings and dispositions, never the tool payload.
        probes = [
            (r["outcome"], r["elapsed_ms"]) if r["event"] == "observed" else (r["reason"], 0)
            for r in events(tmp_path)
            if r["event"] in ("observed", "denied")
        ]
        print("Interface probes (status, ms)", probes, flush=True)
        assert [s for s, _ in probes] == ["OBSERVED", "OBSERVED"], probes
        assert all(f"modules-{n} accepted" in history for n in (127, 128))
        assert "modules-129 rejected" in history
        return [], f"Counterexample [C:{selected[0]}@1] [C:{selected[1]}@2]"

    with local_messages(tmp_path, env, respond) as received:
        out = run_flash(
            tmp_path, repo, env, dsh, flags, b"Inspect the API and module count boundary"
        )
    assert out.returncode == 0 and len(received) == 3, out.stderr[-500:]
    trace = events(tmp_path)
    assert [r["valid"] for r in trace if r["event"] == "cited"] == [True, True]
    assert trace[-1]["attempts"] == 2 and trace[-1]["disposition"] == "CHECKED"
    (log,) = proof.glob("review-*.jsonl")
    review = json.loads(log.read_text().splitlines()[-1])["review"]
    answers = review["assessments"]
    assert {k: v["status"] for k, v in answers.items()} == dict(
        server="VERIFIED", inventory="VERIFIED", capture="VERIFIED", upper_bound="CONTRADICTED"
    )
    assert answers["inventory"]["evidence"] == answers["capture"]["evidence"]
    assert answers["inventory"]["evidence"] != answers["upper_bound"]["evidence"]
    assert before == (snapshot(repo).fingerprint, service.store.head())


def test_product_check_after_model_exit(service, repo, tmp_path):
    from cairn.git import git
    from evaluation.development.flash.construction.exercise import tree, write

    from .dsh_product_case import SECOND, policy

    write(repo, tree("partial") | {"tests/public/test_rate.py": SECOND})
    git(repo, "add", "--", ".")
    git(repo, "commit", "-qm", "Synthetic delivery")
    pin = service.store.head()
    dsh, env = settings(tmp_path, tmp_path / "cfg")
    env["CAIRN_BWRAP"] = os.environ["CAIRN_BWRAP"]
    path = tmp_path / "private-review.json"
    path.write_text(json.dumps(policy()))
    path.chmod(0o600)
    approved = sha(path.read_bytes())
    for digest, status in [(approved, 2), ("a" * 64, 1)]:
        with local_messages(tmp_path, env, lambda _: ([], "DONE")) as requests:
            out = run_flash(
                tmp_path,
                repo,
                env,
                dsh,
                ["--release-policy", path, "--release-sha256", digest],
                b"Review the delivery.",
                temporary=True,
            )
        assert out.returncode == status, out.stderr[-400:]
        if status == 2:
            assert len(requests) == 1 and b"Cairn release BLOCKED" in out.stderr
            assert out.stdout.strip() == b"DONE"
            assert all(
                s not in json.dumps(requests) for s in (str(path), approved, "boolean-1023")
            )
        else:
            assert not requests
    assert service.store.head() == pin
