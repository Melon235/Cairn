"""Check the frozen contract, its Cloud delta and the detached offline attestation."""

import json
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

from evaluation.development.flash.construction.trial import ledger, protocol
from evaluation.development.flash.construction.trial.base import digest, encode, sha
from evaluation.development.flash.construction.trial.ledger import require

from . import claim, identity
from .gate import VERSION, no_duplicates
from .tls import CA, ENDPOINT

BASE = "456f5ad9887ea2f02588f1ba3e579ebeb6406335"
OFFLINE = "ce148e9f110d608c09a4b31239bc15db5e3cba52"
OLD = "10d091cf6463681338e140c9bcbff6092cb7df2e7b95968df3aa401548a20f7c"
CLOUD = "5730512ad65f3ad3bd92555882b43e9d35bb39693755d56f3b0751055b2fc78d"
DELTA = {
    "node": "v24.22.3",
    "sandbox": "573236e5328ac2ebb08f59ae3a9805b4f8d12bdef14be8af4450d5463294985f",
}
AUDITED = {
    "checks.log": "12bf1430c72543734a8610e5bc0c61c81988a2409d32abb872bdae35df5971b8",
    "facts.log": "5724a9c6b497df9691e2b3e47539efec58fb97b9358bc721477916eb72a5e690",
    "audit.json": "bff9cf5013b09fabd82253a5633646d475d847a59df33562772156fc5b73a3c9",
    "yard.log": "3e84e0f29f59d64c904ce0a36d2e80ad6bc4c89dc66adc1d27d976a487f3c3bf",
}
HERE = Path(__file__).resolve().parent
ROOT = protocol.ROOT
PUBLIC = HERE / "registration.json"
SEAL = HERE / "preflight.json"
HOST = Path("/workspace/.cairn-p1")
FLASH = ROOT / "evaluation/development/flash"


def checksum(p):
    return sha(p.read_bytes())


def read(p):
    return json.loads(p.read_bytes(), object_pairs_hook=no_duplicates)


def compare(original, current):
    require(digest(original) == OLD, "Unknown original")
    expected = deepcopy(original)
    expected["environment"].update(DELTA)
    require(encode(current) == encode(expected) and digest(current) == CLOUD, "Contract drift")


def material():
    """Rebuild the entire JSON, including tickets, plan, interventions and limits."""
    path = protocol.PROTOCOL
    original = read(path)
    claim.git("merge-base", "--is-ancestor", BASE, OFFLINE)
    claim.git("merge-base", "--is-ancestor", OFFLINE, "HEAD")
    blob = subprocess.check_output(
        ["git", "--no-replace-objects", "cat-file", "blob", f"{BASE}:{path.relative_to(ROOT)}"],
        cwd=ROOT,
    )
    require(blob == path.read_bytes(), "Changed original bytes")
    lock = checksum(HERE.parent / "package-lock.json")
    dsh = HOST / "home/.cache/cairn-codex" / lock / "node_modules/.bin/dsh"
    box = HOST / "bwrap"
    require(checksum(box) == checksum(Path("/usr/bin/bwrap")), "Alternate sandbox")
    current = protocol.protocol(dsh, box)
    compare(original, current)
    return current


def sources():
    files = [
        ROOT / "Makefile",
        FLASH / "check.sh",
        FLASH / "audit.py",
        FLASH / "construction/trial/recount.py",
        FLASH / "construction/trial/diagnostics.py",
        FLASH / "construction/trial/meter.test.mjs",
        HERE.parent / "package.json",
        HERE.parent / "package-lock.json",
        *HERE.parent.glob("*.sh"),
        *HERE.parent.glob("*.py"),
        *HERE.glob("*.py"),
        *HERE.glob("*.mjs"),
        *(ROOT / "tests/integration").glob("cloud03*.py"),
        *(ROOT / "tests/integration").glob("dsh_yard*.py"),
        *(ROOT / "tests/unit").glob("test_yard*.py"),
        ROOT / "tests/integration/dsh_transport.py",
        ROOT / "tests/integration/dsh_release_case.py",
    ]
    require(all(p.is_file() and not p.is_symlink() for p in files), "Untrusted source")
    return {str(p.relative_to(ROOT)): checksum(p) for p in sorted(files)}


def registration(descriptor):
    require(
        set(descriptor) == {"public", "instance"}
        and all(re.fullmatch("[a-f0-9]{64}", s) for s in descriptor.values())
        and descriptor["public"] != ledger.RUN_KEY,
        "Bad identity",
    )
    frozen = material()
    return dict(
        version="yard-cloud-03-v1",
        base=BASE,
        offline_head=OFFLINE,
        identity=descriptor,
        original=OLD,
        original_file_sha256=checksum(protocol.PROTOCOL),
        replace_environment=DELTA,
        cloud_protocol=digest(frozen),
        executors=sources(),
        binaries=dict(node=checksum(Path(shutil.which("node"))), ca=checksum(Path(CA))),
        transport=dict(
            endpoint=ENDPOINT,
            method="POST",
            version=VERSION,
            redirects=0,
            automatic_retries=0,
            concurrency=1,
            tls="CONNECT/CA/hostname",
            credential="dsh-managed signed grant reference over Unix IPC",
            binding="trusted egress only, no live adapter admitted",
        ),
        launch=dict(
            branch=claim.REF,
            repository=claim.ORIGIN,
            purpose="start-once",
            resume=False,
            signing="Ed25519",
            parent_required=True,
            marker=claim.MARKER,
            lock="local exclusive + remote fast-forward",
        ),
        limits=frozen["limits"],
        pricing=frozen["pricing"],
        model=frozen["model"],
        thinking=frozen["thinking"],
        plan_sha256=digest(frozen["plan"]),
        tickets_sha256=digest(frozen["tickets"]),
        previous_trial=dict(
            sessions=0,
            requests=0,
            spent_nusd=0,
            open_leases=0,
            basis="migration record, operator statement and local inventory",
        ),
    )


def attestation(record, evidence):
    require(
        set(evidence) == {*AUDITED, "rehearse.log", "controls.log"}
        and AUDITED.items() <= evidence.items()
        and all(re.fullmatch("[a-f0-9]{64}", v) for v in evidence.values()),
        "Wrong evidence",
    )
    return dict(
        purpose="offline-preflight-only",
        registration=digest(record),
        offline=True,
        rehearsal=12,
        disconnect=True,
        controls=True,
        positions=72,
        retries=6,
        limit_nusd=10_000_000_000,
        evidence=evidence,
        launch_authorized=False,
    )


def verify_cloud():
    record = read(PUBLIC)
    require(encode(record) == encode(registration(record["identity"])), "Cloud drift")
    seal = read(SEAL)
    statement = attestation(record, seal["payload"]["evidence"])
    claim.verify(seal, record["identity"]["public"], statement)
    return record


def report(folder, mode):
    identity.check(folder, directory=True)
    require(folder.parent == identity.ROOT / "reports", "Wrong report location")
    path = folder / (mode + ".log")
    controller = folder / "controller.log"
    for p in (controller, path):
        identity.check(p)
    status = controller.read_text()
    require(
        status.count("OK ") == 6
        and "BLOCKED" not in status
        and f"{mode} passed." in status
        and OFFLINE in status,
        "Failed preflight",
    )
    raw = path.read_text()
    require(
        "failed" not in raw
        and "skipped" not in raw.replace("# skipped 0", "")
        and " ERROR " not in raw,
        "Failed or skipped test",
    )
    if mode == "rehearse":
        found = re.findall(r"Checked relay (\d+) (\d+) (True|False)", raw)
        expect = [("1", "1", "True"), ("2", "2", "False")]
        expect.extend((str(i), "5", "False") for i in range(1, 13))
        positions = re.findall(r"^YARD (\d[NGB]) 0 ", raw, re.M)
        require(
            found == expect
            and positions
            == [
                str(s["stage"]) + s["arm"]
                for s in ledger.SCHEDULE
                if s["feature"] == "quantity"
            ]
            and re.search(r"^2 passed in ", raw, re.M),
            "Incomplete rehearsal",
        )
    else:
        require(
            re.search(r"^75 passed in ", raw, re.M)
            and all(
                f"# {line}\n" in raw
                for line in (
                    "tests 8",
                    "pass 8",
                    "fail 0",
                    "cancelled 0",
                    "skipped 0",
                    "todo 0",
                )
            ),
            "Incomplete controls",
        )
    return checksum(path)


def seal_offline(offline, yard, rehearsal, controls):
    """One-time offline attestation. Writes no start permit, lease or result."""
    require(not PUBLIC.exists() and not SEAL.exists(), "Already registered")
    require(
        claim.git("rev-parse", "HEAD") == OFFLINE
        and claim.git("symbolic-ref", "HEAD") == claim.REF
        and not protocol.SEALED.exists()
        and not (ROOT / claim.MARKER).exists(),
        "Wrong preflight base",
    )
    identity.pristine(identity.ROOT)
    for filename, expected in AUDITED.items():
        folder = yard if filename == "yard.log" else offline
        identity.check(folder, directory=True)
        identity.check(folder / filename)
        require(checksum(folder / filename) == expected, "Offline evidence drift")
    result = subprocess.check_output(
        [
            sys.executable,
            "-IB",
            FLASH / "audit.py",
            "--full-run",
            offline / "checks.log",
            offline / "facts.log",
        ]
    )
    require(sha(result) == AUDITED["audit.json"], "Independent audit mismatch")
    evidence = {
        **AUDITED,
        "rehearse.log": report(rehearsal, "rehearse"),
        "controls.log": report(controls, "controls"),
    }
    key, descriptor = identity.local()
    record = registration(descriptor)
    seal = claim.signed(attestation(record, evidence), key)
    for path, value in ((PUBLIC, record), (SEAL, seal)):
        with path.open("x") as f:
            json.dump(value, f, sort_keys=True, indent=2)
            f.write("\n")


if __name__ == "__main__":
    os.umask(0o077)
    require(
        not {"DEEPSEEK_API_KEY", "NODE_OPTIONS", "CAIRN_DSN", "DSH_HOME", "YARD_SPEC"}
        & os.environ.keys(),
        "Use a clean environment",
    )
    if len(sys.argv) == 6 and sys.argv[1] == "--seal-offline":
        seal_offline(*map(Path, sys.argv[2:]))
    else:
        require(len(sys.argv) == 1, "Expected no arguments")
    reviewed = verify_cloud()
    print("Verified offline registration", digest(reviewed))
    print("No paid admission.")
