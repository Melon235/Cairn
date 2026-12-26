"""One separately authorized invocation. Never enabled by Make, CI or replay."""

import argparse
import fcntl
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ...multifile.request_run import check_tls
from ...multifile.run import private
from ...pilot.billing import store
from . import host
from .base import baseline, changed, digest, encode, scope, sha, tree_hash
from .judge import judge
from .ledger import RUN_KEY, SCHEDULE, Journal, inspect, name, reconcile, require
from .protocol import ROOT, SEALED, contract, verify

PERMIT = "0ddd543089ca7240678a6540f1d6583c8cdacd7a4ad23bca4a7c387ec8a1bb65"


def authorize(root):
    require(
        not SEALED.exists()
        and root.is_absolute()
        and root.resolve() == root
        and not root.is_relative_to(ROOT)
        and root.stat().st_uid == os.getuid()
        and not root.stat().st_mode & 0o077,
        "Private trial folder required",
    )
    permission = root / "authorized.sha"
    seal = root / "admitted.json"
    secret = root / "yard-signing.bin"
    require(
        all(private(p) for p in (permission, seal, secret))
        and sha(permission.read_bytes() + str(root).encode()) == PERMIT,
        "Invalid authorization",
    )
    key = Ed25519PrivateKey.from_private_bytes(secret.read_bytes())
    require(key.public_key().public_bytes_raw().hex() == RUN_KEY, "Invalid run signer")
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    frozen = verify(dsh, Path(os.environ["CAIRN_BWRAP"]))
    admission = json.loads(seal.read_bytes())
    require(
        admission["frozen"] == digest(frozen)
        and admission["offline"] is True
        and admission["rehearsal"] == 12
        and admission["positions"] == 72
        and admission["retries"] == 6
        and admission["limit_nusd"] == 10_000_000_000,
        "Preflight not sealed",
    )
    dsn = urlsplit(os.environ["CAIRN_DSN"])
    require(
        dsn.scheme == "postgresql"
        and dsn.hostname == "127.0.0.1"
        and dsn.port
        and dsn.path == "/cairn_flash"
        and not dsn.query
        and not dsn.fragment,
        "Temporary database only",
    )
    require(
        not any(
            k in os.environ
            for k in (
                "DEEPSEEK_API_KEY",
                "DEEPSEEK_BASE_URL",
                "CAIRN_CONFIG",
                "DSH_HOME",
                "NODE_OPTIONS",
                "CAIRN_SYNTHETIC_SPEC",
                "CAIRN_REQUEST_SPEC",
                "YARD_SPEC",
            )
        ),
        "Disable host overrides",
    )
    credentials = Path.home() / ".dsh/.credentials.yaml"
    require(private(credentials), "Owner-managed credentials required")
    return frozen, dsh, credentials, key


def restore(row, slot, before, patch):
    """Untrusted snapshots only contribute authorized UTF-8 data to their own next slot."""
    require(
        row["grade"]["before"] == tree_hash(before) and row["raw"]["patch"] == digest(patch),
        "Wrong patch parent or digest",
    )
    after = {**before, **{p: value.encode() for p, value in patch.items()}}
    require(
        scope(before, after, slot["stage"])
        and changed(before, after) == sorted(patch)
        and row["grade"]["edits"] == sorted(patch)
        and tree_hash(after) == row["grade"]["after"],
        "Wrong scope or delivery hash",
    )
    return after


def chains():
    start = baseline()
    return {(s["feature"], s["arm"]): [start] for s in SCHEDULE}


def history(root, rows, frozen, signer):
    snapshots = chains()
    for row in rows:
        signature = (root / "signatures" / (row["slot"] + ".sig")).read_bytes()
        signer.verify(signature, encode(row).encode())
        position = SCHEDULE[row["position"] - 1]
        require(contract(frozen, position) == row["contract"], "Changed contract")
        if row["bill"]["lost"]:
            continue
        patch = json.loads((root / "patches" / (row["slot"] + ".json")).read_bytes())
        chain = snapshots[position["feature"], position["arm"]]
        chain.append(restore(row, position, chain[-1], patch))
    return snapshots


def finished(raw):
    settled = [e for e in raw["events"] if e["type"] == "settled"]
    return bool(
        raw["code"] == 0
        and raw["output"]
        and not raw["timeout"]
        and settled
        and settled[-1]["why"] in {"end_turn", "stop_sequence"}
        and not any(e["type"] == "halt" for e in raw["events"])
    )


def run_locked(root):
    frozen, dsh, credentials, signer = authorize(root)
    for name_ in ("patches", "sessions", "seeds", "signatures"):
        (root / name_).mkdir(exist_ok=True, mode=0o700)
    journal = Journal(root / "leases", "official")
    snapshots = history(root, journal.rows, frozen, signer.public_key())
    require(
        {p.name for p in (root / "signatures").iterdir()}
        == {row["slot"] + ".sig" for row in journal.rows},
        "Incomplete local receipts",
    )
    require(
        {p.name for p in (root / "patches").iterdir()}
        == {row["slot"] + ".json" for row in journal.rows if row["grade"] is not None},
        "Missing or unaccounted snapshots",
    )
    while journal.state["done"] < len(SCHEDULE):
        start = time.monotonic()
        n = journal.state["done"]
        slot = SCHEDULE[n]
        feature, stage, arm = slot["feature"], slot["stage"], slot["arm"]
        planned = name(slot)
        key = planned + ("-retry" if journal.state["retry"] else "")
        chain = snapshots[feature, arm]
        prior = chain[-1]
        signature = contract(frozen, slot)
        grouping = "pair" if arm != "N" and stage == 1 else arm.lower()
        project = "yard" + digest([signature, grouping])[:16]
        folder = root / "sessions" / digest(key)[:16]
        seed = root / "seeds" / project
        existing = (seed / "index.json").exists()
        print("PREPARE", n + 1, key, flush=True)
        prepared = host.prepare(seed, folder, slot, chain, project, dsh, credentials)
        require(verify(dsh, Path(os.environ["CAIRN_BWRAP"])) == frozen, "Material drift")
        try:
            check = check_tls()  # TLS handshake only. No API request or secret.
        except OSError:
            # No lease, dsh process or model traffic yet. Keep a diagnostic
            # copy while allowing the same unstarted position to prepare again.
            location = root / ("preflight-" + str(time.time_ns()))
            folder.rename(location)
            prepared[0].rename(location / "prepared")
            raise
        lease = journal.reserve(signature)
        print("START", n + 1, key, len(journal.rows) + 1, journal.state["spent"], flush=True)
        after, raw = host.launch(prepared, folder, dsh, prior, lease, frozen=digest(frozen))
        raw.update(seed_reused=existing, tls=check, prior=tree_hash(prior))
        store(folder / "observed.json", raw)
        bill = inspect(raw, arm, journal.state["spent"])
        if bill["lost"]:
            require(prior == after, "A first-request failure cannot change the worktree")
            grade = None
        else:
            grade = judge(prior, after, feature, stage, finished(raw))
            patch = {p: after[p].decode() for p in grade["edits"]}
            store(root / "patches" / (key + ".json"), patch)
            raw["patch"] = digest(patch)
        raw["wall_ms"] = round((time.monotonic() - start) * 1000)
        row = journal.settle(raw, grade)
        with (root / "signatures" / (key + ".sig")).open("xb") as f:
            f.write(signer.sign(encode(row).encode()))
            f.flush()
            os.fsync(f.fileno())
        if grade is not None:
            chain.append(restore(row, slot, prior, patch))
        # Do not surface quality, code or hidden feedback during the paid test.
        print(
            "SETTLED" if grade is not None else "UNANSWERED",
            key,
            journal.state["done"],
            len(journal.rows),
            bill["requests"],
            journal.state["spent"],
            flush=True,
        )
    result = reconcile(journal.rows, complete=True)
    history(root, journal.rows, frozen, signer.public_key())
    store(root / "completed.json", result)
    print("COMPLETE", encode(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-run", type=Path, required=True)
    root = parser.parse_args().authorized_run
    os.umask(0o077)
    if not root.is_absolute() or root.resolve() != root or not private(root / "authorized.sha"):
        raise PermissionError
    with (root / "authorized.sha").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_locked(root)


if __name__ == "__main__":
    main()
