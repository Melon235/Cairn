"""A single, auditable pre-dispatch denial. No authority to execute tools or submit requests."""

import json

from ..pilot.billing import measured
from ..pilot.tasks import encode, sha
from .analysis import require
from .ledger import SCHEDULE
from .tasks import HERE

PREFIX = 22
PREFIX_HASH = "7abd097f32e66fcf735fb6b84bcb439825b43cb672ebf44b74e5936634723913"
PROOFS = "d86d906fdb89ffa7627b938a7d3325398406d1e752eca24b0553e43f4a77d9e6"
DENIED_DIGEST = "742c1c58802ce769c5e93f25d14b574df77fb9a0e4ff550e968c983f5d409c52"
HEAD = "0b71aae9c81337f3eb2bc7f49bb899a5d9dbf94e"
FACTS = "f68ab1c282c1603f2c407f40b2d51c9d4c86da6b4d098594e33a5e72e5dc09c0"


def input_rows(folder):
    items = [json.loads(p.read_bytes()) for p in folder.glob("M*.json")]
    return sorted(items, key=lambda r: r["attempt"])


def denial(row, proof):
    """Prove an unregistered G call was stopped *before* next(). Other halts stay fatal."""
    a = row["assessment"]
    e = proof["events"]
    require(
        row["planned"].endswith("-G")
        and row["accounted"]
        and row["stop"]
        and not row["open"]
        and not a["ready"]
        and a["hard_violation"]
        and not a["overflow"]
        and not a["final"]["strict"]
        and not a["raw"]["strict"]
        and a["tools"].get("cairn_verify") == a["tool_errors"].get("cairn_verify") == 1
        and a["check_ms"]["cairn_verify"] == 0
        and proof["code"] == 1
        and not proof["timeout"]
        and not proof["overflow"]
        and proof["recalled"]
        and not proof["evidence"]
        and not a["bridge"]
    )
    require(measured(e) == row["calls"] and e[-4]["type"] == "settled")
    require(
        e[-4]["why"] == "tool_use"
        and e[-3] == {"type": "halt", "reason": "scope"}
        and e[-1] == {"type": "halt", "reason": "concurrent"}
        and not any(x["type"] == "halt" for x in e[:-3])
    )
    call = e[-2]
    require(
        call["type"] == "result"
        and call["name"] == "cairn_verify"
        and call["ok"] is False
        and call["digest"] == DENIED_DIGEST
        and call["receipt"] is call["observed"] is call["path"] is None
        and call["edits"] == a["edits"]
        and call["source"] == a["source"]
    )
    allowed = {"cairn_read", "read", "run_checks"}
    if a["reference"].get("hidden") is not None:
        allowed.add("edit")
    for x in e[:-3]:
        if x["type"] == "request":
            require(x["tools"] == sorted(allowed) and x["kind"] == "main")
        if x["type"] in ("tool_time", "result"):
            require(x["name"] in allowed)
    return {
        "slot": row["slot"],
        "requests": len(row["calls"]),
        "offered": sorted(allowed),
        "halt_chain": ["scope", "cairn_verify:error", "concurrent"],
        "dispatched": False,
        "error_digest": call["digest"],
        "evidence_sha256": sha(encode(proof) + "\n"),
    }


def sealed(items):
    prefix = items[:PREFIX]
    require(sha(encode(prefix)) == PREFIX_HASH)
    require([r["planned"] for r in prefix] == list(SCHEDULE[:PREFIX]))
    require(sum(r["held"] for r in prefix) == 20_675_556)
    require(sum(len(r["calls"]) for r in prefix) == 100)
    require(all(r["accounted"] and not r["open"] for r in prefix))
    require([r["slot"] for r in prefix if r["stop"]] == ["M08-G"])
    require(prefix[-1]["assessment"]["head"] == HEAD)


def initial(folder):
    items = input_rows(folder)
    require(len(items) == PREFIX and not list(folder.glob("*.new")))
    sealed(items)
    files = {p.stem: sha(p.read_bytes()) for p in (folder / "proof").glob("*.json")}
    require(sha(encode(files)) == PROOFS)
    require(
        json.loads((folder / "protocol.json").read_bytes())
        == json.loads((HERE / "protocol.json").read_bytes())
    )
    for row in items:
        proof = json.loads((folder / "proof" / (row["slot"] + ".json")).read_bytes())
        require(measured(proof["events"]) == row["calls"])
        if row["stop"]:
            denial(row, proof)
    return items
