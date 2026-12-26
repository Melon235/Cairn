"""Build release artifacts, then exercise the installed wheel outside the checkout."""

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
VERSION = PROJECT["version"]
STEM = PROJECT["name"].replace("-", "_") + "-" + VERSION
SQL = {"001_projection.sql", "002_evidence.sql", "003_archives.sql", "004_wiki_pages.sql"}
HELP = {
    "": ["--config", "closure", "capture"],
    "project bind": ["--repo", "--home", "--project", "--workspace"],
    "serve": ["--transport", "stdio"],
    "context": ["request"],
    "query": ["request"],
    "capture": ["request"],
    "dsh-index": ["--source-root", "--tests-root", "--commits", "--package-tests"],
    "dsh-recall": ["--atlas-local", "--retrieval", "vector", "atlas-required", "--host-json"],
    "dsh-read": ["--help"],
    "dsh-reader": ["--socket", "--retrieval", "vector", "--idle-seconds", "--keep-models"],
    "dsh-identify": ["--help"],
    "dsh-assess": ["--host-json", "--validate-policy", "--turn-worker"],
    "dsh-release": ["--policy", "--policy-sha256", "--validate-only"],
    "dsh-faults": ["--source-root", "--tests-root", "--commits"],
    "dsh-lesson": ["request"],
    "plan-checks": ["request"],
    "plan-handoff": ["request"],
    "change-get": ["key"],
    "closure": ["check", "--key", "--change-id"],
    "proposal": ["--digest", "--expected-revision", "approve", "reject"],
    "maintenance tick": ["--due-only"],
    "archive create": ["--project", "--key"],
    "archive status": ["archive_id"],
    "archive verify": ["archive_id"],
    "archive retry": ["archive_id"],
    "archive restore": ["archive_id", "--target"],
    "index": ["sync", "--full"],
    "wiki": ["build", "get"],
    "wiki get": ["page_id", "--section-id", "--page-version", "--view"],
    "rebase": ["--expected-revision", "--code-commit"],
}


def inspect_release(artifacts, clean):
    (wheel,) = artifacts.glob("*.whl")
    (source,) = artifacts.glob("*.tar.gz")
    assert source.name == STEM + ".tar.gz" and wheel.name.startswith(STEM + "-")
    with zipfile.ZipFile(wheel) as pkg:
        assert pkg.testzip() is None
        names = set(pkg.namelist())
        assert len(names) == len(pkg.namelist())
        assert all(name.startswith(("cairn/", STEM + ".dist-info/")) for name in names)
        expected = {
            "cairn/" + name
            for name in SQL | {p.name for p in (ROOT / "src/cairn").glob("*.py")}
        }
        assert {name for name in names if name.startswith("cairn/")} == expected
        for name in expected:
            assert pkg.read(name) == (ROOT / "src" / name).read_bytes()
    # Read the lock and demo from the distribution. Do not make the checkout
    # or even an extracted src/ tree available to the installed client.
    with tarfile.open(source, "r:gz") as archive:
        needed = {
            "uv.lock",
            "pyproject.toml",
            "README.md",
            ".python-version",
            "Makefile",
            "scripts/demo_postgres.sh",
            "integrations/dsh/README.md",
            "integrations/dsh/index.mjs",
            "integrations/dsh/flash.mjs",
            "integrations/dsh/assessment.mjs",
            "integrations/dsh/assessment-view.mjs",
            "integrations/dsh/turn-ledger.mjs",
            "integrations/dsh/final-answer.mjs",
            "evaluation/development/flash/audit.py",
            "evaluation/development/flash/replay.py",
            "evaluation/development/flash/evidence/facets.json",
            "evaluation/development/flash/check.sh",
            "evaluation/development/flash/RESULTS.md",
            "evaluation/development/flash/results.csv",
            "evaluation/development/flash/predicates.jsonl",
            "evaluation/development/flash/verify.runtime-cases.json",
            "evaluation/development/flash/inventory.json",
            "evaluation/development/flash/acceptance.json",
            "evaluation/development/flash/calibration.json",
            "evaluation/development/flash/evidence/ablation.json",
            "evaluation/development/flash/evidence/acceptance.json",
            "evaluation/development/flash/evidence/calibration-initial.json",
            "evaluation/development/flash/evidence/calibration.json",
            "evaluation/development/flash/evidence/candidate.json",
            "evaluation/development/flash/evidence/checks.json",
            "evaluation/development/flash/evidence/delivery.json",
            "evaluation/development/flash/evidence/loopback.json",
            "evaluation/development/flash/evidence/qualification.json",
            "evaluation/development/flash/evidence/replay.tsv",
            "evaluation/development/flash/evidence/timings.json",
            "evaluation/development/flash/pilot/manifest.json",
            "evaluation/development/flash/pilot/protocol.json",
            "evaluation/development/flash/pilot/billing.py",
            "evaluation/development/flash/pilot/fixtures.py",
            "evaluation/development/flash/pilot/recount.py",
            "evaluation/development/flash/pilot/report.py",
            "evaluation/development/flash/pilot/run.py",
            "evaluation/development/flash/pilot/tasks.py",
            "evaluation/development/flash/pilot/results/README.md",
            "evaluation/development/flash/pilot/results/run.json",
            "evaluation/development/flash/pilot/results/sessions.jsonl",
            "evaluation/development/flash/pilot/results/summary.json",
            "evaluation/development/flash/pilot/AMENDMENT.md",
            "evaluation/development/flash/pilot/amendment.json",
            "evaluation/development/flash/pilot/amendment.py",
            "evaluation/development/flash/pilot/recovery.py",
            "evaluation/development/flash/pilot/comparison.py",
            "evaluation/development/flash/pilot/results/interruption/README.md",
            "evaluation/development/flash/pilot/results/interruption/P22-A.json",
            "evaluation/development/flash/pilot/results/interruption/P22-A.diagnostic.json",
            "evaluation/development/flash/pilot/results/interruption/diagnostics.jsonl",
            "evaluation/development/flash/pilot/results/interruption/recovery.json",
            "evaluation/development/flash/pilot/results/interruption/run.json",
            "evaluation/development/flash/pilot/results/interruption/sessions.jsonl",
            "evaluation/development/flash/pilot/results/interruption/summary.json",
            "evaluation/development/flash/pilot/results/continuation/README.md",
            "evaluation/development/flash/pilot/results/continuation/diagnostics.jsonl",
            "evaluation/development/flash/pilot/results/continuation/pairs.csv",
            "evaluation/development/flash/pilot/results/continuation/run.json",
            "evaluation/development/flash/pilot/results/continuation/sessions.jsonl",
            "evaluation/development/flash/pilot/results/continuation/settlement.json",
            "evaluation/development/flash/pilot/results/continuation/summary.json",
            "integrations/dsh/trace.mjs",
            "integrations/dsh/report.mjs",
            "integrations/dsh/close.mjs",
            "integrations/dsh/context.mjs",
            "integrations/dsh/history.mjs",
            "integrations/dsh/retrieval.mjs",
            "integrations/dsh/reader.mjs",
            "integrations/dsh/test/history.test.mjs",
            "integrations/dsh/test/retrieval.test.mjs",
            "integrations/dsh/verification.mjs",
            "integrations/dsh/sources.mjs",
            "integrations/dsh/test/verification.test.mjs",
            "integrations/dsh/test/context.test.mjs",
            "integrations/dsh/test/trace.test.mjs",
            "integrations/dsh/install.mjs",
            "integrations/dsh/run.mjs",
            "integrations/dsh/package.json",
            "integrations/dsh/test/plugin.test.mjs",
            "scripts/codex_session.py",
            "docs/demo.md",
            "docs/evidence/demo.jsonl",
            "docs/evidence/wiki-g1.jsonl",
            "docs/evidence/rerank-g2.jsonl",
            "docs/evidence/wiki-g3.jsonl",
            "docs/evidence/wiki-g4.jsonl",
            "docs/interface.md",
            "docs/adr/0013-incremental-publication.md",
            "docs/adr/0015-source-selection-and-checks.md",
            "docs/operations.md",
            "docs/acceptance.md",
            "examples/mcp.toml",
            "examples/dsh/cairn-interface.policy.json",
            "examples/dsh/parcel.release.json",
            "examples/mcp-rerank.toml",
            "examples/rerank.env.example",
            "evaluation/development/tasks.json",
            "evaluation/development/judge.py",
            "evaluation/maintenance.py",
            "evaluation/replay_context.py",
            "tests/integration/diagnosis_case.py",
            "tests/integration/session_rerank_case.py",
            "examples/AGENTS-bridge.md",
            "evaluation/pilot/results/observations.jsonl",
        }
        for name in ("archive", "context", "update"):
            needed.update(
                f"skills/project-memory-{name}/{path}"
                for path in ("SKILL.md", "references/events.json", "references/workflow.md")
            )
        flash = "evaluation/development/flash"
        flows = f"{flash}/multifile"
        protocol = json.loads((ROOT / flows / "protocol.json").read_bytes())
        needed.update(protocol["sources"])
        yard = f"{flash}/construction/trial"
        frozen = json.loads((ROOT / yard / "protocol.json").read_bytes())
        # Load the installed wheel, never a second copy of the Python package.
        needed.update(path for path in frozen["sources"] if not path.startswith("src/"))
        needed.update(
            f"{yard}/{name}"
            for name in (
                "protocol.json",
                "recount.py",
                "diagnostics.py",
                "meter.test.mjs",
            )
        )
        needed.update({f"{flash}/P1.md", f"{flash}/construction/README.md"})
        needed.update(
            f"{flash}/latency/{name}"
            for name in ("README.md", "runs.jsonl", "report.py", "p1-first-step.json")
        )
        needed.update(
            f"{flows}/{name}"
            for name in (
                "protocol.json",
                "AMENDMENT.md",
                "RETRY.md",
                "REQUESTS.md",
                "resume.py",
                "review_stop.py",
                "accounting.py",
                "remaining.py",
                "request_account.py",
                "request_host.py",
                "request_run.py",
                "metered.mjs",
                "metered.test.mjs",
                "tally.py",
                "recheck.py",
                "results/README.md",
                "results/summary.json",
                "results/review.json",
                "results/recheck.json",
                "results/sessions.jsonl",
                "results/triples.csv",
                "results/hashes.json",
            )
        )
        needed |= {
            str(f.relative_to(ROOT))
            for f in (ROOT / "examples/import_demo").iterdir()
            if f.suffix in {".py", ".md"}
        }
        supplied = set()
        for entry in archive:
            if entry.isdir():
                continue
            assert entry.isfile() and entry.name.startswith(STEM + "/")
            name = entry.name.split("/", 1)[1]
            assert name not in supplied
            supplied.add(name)
            assert not Path(name).is_absolute()
            assert not {"..", ".git", ".cairn", ".runtime", "__pycache__"} & set(
                Path(name).parts
            )
            assert not Path(name).name.startswith(".env")
            if name in needed:
                data = archive.extractfile(entry).read()
                assert data == (ROOT / name).read_bytes()
                destination = clean / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
                needed.remove(name)
        assert not needed, needed
    for file in (source, wheel):
        print(file.name, hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)
    return wheel


def check(base):
    if not os.getenv("CAIRN_DSN") or not __debug__:
        raise SystemExit("Set CAIRN_DSN for a disposable database and run without -O.")
    environment = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CAIRN_", "PYTHON", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"))
    }
    clean = base / "client"
    clean.mkdir()
    artifacts = base / "out"
    venv = base / "environment"
    environment["UV_PROJECT_ENVIRONMENT"] = str(venv)

    def run(*cmd, cwd=clean, output=False, demo=False):
        env = environment.copy()
        if demo:
            env["CAIRN_DSN"] = os.environ["CAIRN_DSN"]
        return subprocess.run(
            cmd,
            env=env,
            cwd=cwd,
            check=True,
            text=True,
            stdout=subprocess.PIPE if output else None,
            timeout=300,
        ).stdout

    run("uv", "lock", "--check", cwd=ROOT)
    run("uv", "build", "--no-build-logs", "--out-dir", artifacts, cwd=ROOT)
    wheel = inspect_release(artifacts, clean)
    run("uv", "sync", "--frozen", "--no-dev", "--no-install-project")
    python = venv / "bin/python"
    cli = venv / "bin/cairn"
    assert not cli.exists()
    run("uv", "pip", "install", "--python", python, "--no-deps", wheel)
    run("uv", "pip", "check", "--python", python)
    run(
        python,
        "-I",
        "-c",
        "from pathlib import Path\n"
        "import sys, cairn, importlib.util\n"
        "path = Path(cairn.__file__).resolve()\n"
        "assert path.is_relative_to(sys.prefix) and 'site-packages' in path.parts\n"
        "assert importlib.util.find_spec('pytest') is None\n"
        "print(sys.version.split()[0], cairn.__version__, 'installed in site-packages')",
    )
    assert run(cli, "--version", output=True).strip() == VERSION
    # Recount the packaged observations with the wheel environment, with neither
    # project sources nor any of the development-only dependencies available.
    recount = json.loads(
        run(python, "-IB", "evaluation/development/flash/audit.py", output=True)
    )
    assert recount["controls"]["scenarios"] == 314
    assert recount["loopback"]["scripted_sessions"] == 72
    evidence = clean / "evaluation/development/flash/evidence"
    qualified = json.loads((evidence / "qualification.json").read_bytes())
    assert (
        qualified["runtime"] == json.loads((evidence / "candidate.json").read_bytes())["commit"]
    )
    assert all(qualified["recount"][key] == value for key, value in recount.items())
    assert qualified["result_files"] == {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in evidence.iterdir()
        if f.name not in {"qualification.json", "facets.json"}
    }
    replay = json.loads(
        run(python, "-IB", "evaluation/development/flash/replay.py", output=True)
    )
    assert replay == dict(TN=415, TP=5, current=94, legacy=12)
    print("Recounted packaged offline Flash evidence", flush=True)
    pilot = json.loads(
        run(python, "-SB", "-m", "evaluation.development.flash.pilot.recount", output=True)
    )
    assert not pilot["summary"]["complete"] and pilot["stopped_at"] == "P11-G"
    assert pilot["summary"]["reconciled_calls"] == 58
    print("Reconciled the closed pilot offline without launching dsh", flush=True)
    trial = json.loads(
        run(python, "-SB", "-m", "evaluation.development.flash.pilot.comparison", output=True)
    )
    costs = trial["accounting"]
    assert trial["summary"]["complete"] and trial["comparison"]["all"]["n"] == 36
    assert costs["actual_starts"] == 73 and costs["fully_metered_sessions"] == 72
    assert costs["metered_calls"] == 248 and costs["request_attempts"] == 249
    assert costs["conservative_upper_nusd"] == 831_984_768
    assert trial["sensitivity"]["first_attempt"]["net"] == 0
    print("Recounted 36 Flash pairs and 73 starts offline", flush=True)
    local = json.loads(
        run(python, "-SB", "evaluation/development/flash/latency/report.py", output=True)
    )
    assert local["all"]["faster"] == 18 and local["all"]["saved_pct"] == 35.74
    multifile = json.loads(
        run(python, "-SB", "-m", "evaluation.development.flash.multifile.tally", output=True)
    )
    counts = multifile["billing"]
    assert counts["completed"] == 108 and 109 <= counts["starts"] <= 119
    assert counts["starts"] == 108 + len(counts["lost"])
    assert counts["upper_nusd"] <= 10_000_000_000
    assert multifile["protocol_review"]["same_version_triplets"] == 35
    print("Recounted 18 timing pairs and 36 multi-file Flash triplets offline", flush=True)
    run(
        python,
        "-EB",
        "-c",
        "from evaluation.development.flash.construction.trial import recount as r\n"
        "import json\n"
        "protocol = json.loads(r.PROTOCOL.read_bytes())\n"
        "assert protocol['plan'] == list(r.SCHEDULE) and len(r.SCHEDULE) == 72\n"
        "assert protocol['baseline']['tree'] == r.tree_hash(r.baseline())\n"
        "assert protocol['tickets'] == {f'{p}-{s}': r.definition(p, s) "
        "for p in r.FEATURES for s in range(1,5)}",
    )
    print("Reproduced the Yard base and all 24 milestone definitions offline", flush=True)
    # Optional Node client. Resolve all modules in the copied profile with the
    # wheel's entrypoint, without loading any dsh credentials or model provider.
    if (
        shutil.which("node")
        and int(run("node", "-p", "process.versions.node.split('.')[0]", output=True)) >= 22
    ):
        profile = base / "profiles-only"
        run(
            "node",
            "integrations/dsh/install.mjs",
            "--env-only",
            "--home",
            profile,
            "--cairn",
            cli,
            output=True,
        )
        patches = json.loads((profile / "profiles/cairn/cordis.patch.yml").read_bytes())
        config = patches[-1]["insert"][0]["config"]
        assert (config["preset"], config["retrieval"]) == ("flash", "lexical")
        rejected = subprocess.run(
            [
                "node",
                "integrations/dsh/install.mjs",
                "--env-only",
                "--home",
                profile,
                "--name",
                "legacy",
                "--cairn",
                cli,
                "--retrieval",
                "atlas-required",
            ],
            cwd=clean,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert rejected.returncode and "POLICY_UNSUPPORTED" in rejected.stderr
        assert not (profile / "profiles/legacy").exists()
        plugin = profile / "profiles/cairn/node_modules/cairn-dsh/index.mjs"
        run(
            "node",
            "--input-type=module",
            "-e",
            "const p=await import(process.argv[1]); if(typeof p.apply!=='function')process.exit(1)",
            plugin.as_uri(),
        )
        print("Loaded packaged dsh plugin in a fresh profile", flush=True)
        policy = base / "policy.json"
        policy.write_text(
            json.dumps(
                dict(
                    schema=1,
                    policy_id="cold",
                    project_id="example",
                    workspace_id="dev",
                    roots=["src"],
                )
            )
        )
        policy.chmod(0o600)
        run(
            "node",
            "integrations/dsh/install.mjs",
            "--env-only",
            "--name",
            "flash",
            "--home",
            profile,
            "--cairn",
            cli,
            "--preset",
            "flash",
            "--assessment",
            "assist",
            "--verification-policy",
            policy,
            output=True,
        )
        folder = profile / "profiles/flash"
        patches = json.loads((folder / "cordis.patch.yml").read_bytes())
        by_id = {r["id"]: r for r in patches if "id" in r}
        assert by_id["agent-default-model"]["config"] == dict(
            provider="deepseek-official", model="deepseek-flash"
        )
        assert by_id["compaction-basic"]["config"]["summarizationModel"] == "deepseek-flash"
        for extension in ("session-log-deepseek", "plugin-package-inventory-deepseek"):
            assert by_id[extension]["disabled"] is True
        assert (
            patches[-1]["insert"][0]["config"]["policyDigest"]
            == hashlib.sha256(policy.read_bytes()).hexdigest()
        )
        run(
            "node",
            "--input-type=module",
            "-e",
            "const p=await import(process.argv[1]); if(typeof p.apply!=='function')process.exit(1)",
            (folder / "node_modules/cairn-dsh/index.mjs").as_uri(),
        )
        print("Verified packaged Flash profile and installed policy digest", flush=True)
    for command, expected in HELP.items():
        help_text = run(cli, *command.split(), "--help", output=True)
        assert all(token in help_text for token in expected), command
    schemas = json.loads(run(cli, "schema", output=True))
    assert {
        "ChangeReceipt",
        "ContextPack",
        "ArchiveManifest",
        "Verification",
        "WikiGet",
        "WikiPage",
        "HandoffRequest",
        "FaultReview",
        "DetailRequest",
        "TraceLookup",
        "Recall",
        "HandoffPlan",
    } <= schemas.keys()
    assert "regressions" in schemas["HandoffRequest"]["properties"]
    assert {"assertions", "examples"} <= schemas["HandoffPlan"]["$defs"]["LessonAdvice"][
        "properties"
    ].keys()
    assert "diagnosis" in schemas["Draft"]["properties"]
    assert "retrieval_timings" in schemas["ContextPack"]["properties"]
    assert "wiki_deduplicated" in schemas["ContextPack"]["$defs"]["Coverage"]["properties"]
    print(f"Validated {len(HELP)} help screens and {len(schemas)} schemas", flush=True)
    run(python, "-I", "examples/import_demo/run.py", demo=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="cairn-release-") as tmp:
        check(Path(tmp))
