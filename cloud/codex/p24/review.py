"""Read-only review of the published study. This command has no launch capability."""

import re
import sys

from cairn.safety import scan
from cloud.codex.p21.core import ROOT, digest, disconnected, exact, file, need, raw, sha
from cloud.codex.p23 import admission

from . import evidence, lock, plan, policy
from .follow import design as revision
from .follow import review as follow

MAIN = revision.MAIN
AUXILIARY = revision.AUX
LINKS = "c0f2667131daa84243baf70ecc783d6cee4c22292b3d581f89d37fdc49374f04"
REVISED = "86744c9e2a8206f9350b5f40017fb8eb4962b5933686ca1a89c9a2280c40ca0f"
STRESS = "55cb46909ed1f66a872013aef3725c94a6fae3ad36e3945bc82dfc02cf0e011e"
EDITS = "4585dee630817a697d947c76edcad7f8db6655613667fca51613abf98c642f53"
PREFIXES = "bdd318779303205b653400f1a3d6ce7e273869e732121fba22798ec7c7c31676"
STAMP = "b04faace60eb939faf68f46b535d6c7ee78567212023f280f8017fe71a7daefb"


def signature():
    """The stamp changes if the public study, reader, tests or associated reports change."""
    resources = []
    for folder in (evidence.HERE, ROOT / "src/cairn_navigation", ROOT / "src/cairn_reports"):
        resources.extend(p for p in folder.rglob("*") if p.is_file() and p.suffix != ".pyc")
    resources.extend([ROOT / "docs/navigation.md", ROOT / "docs/reports.md"])
    resources.extend((ROOT / "tests/unit").glob("test_p24_*.py"))
    resources.extend(evidence.HERE.parent.glob("P2.4-*.md"))
    # Future numbered reports are separate studies. Keep this published range closed.
    resources.extend(evidence.HERE.parent / f"Cloud-{n}.md" for n in range(50, 67))
    outputs = {}
    for p in sorted(resources):
        content = file(p)
        if p == evidence.HERE / "review.py":
            content, n = re.subn(
                rb'^STAMP = "[a-f0-9]{64}"$', b'STAMP = ""', content, flags=re.M
            )
            exact(n, 1)
        outputs[p.relative_to(ROOT).as_posix()] = sha(content)
    return digest(outputs)


def controls(dev, fresh, edits):
    """Predeclared minima and a separate stress result, never a production decision."""
    checks = dict(
        development=dev["old"]["screen"],
        history=dev["history"]["screen"],
        fresh=fresh["screen"],
        edits=edits["screen"],
        supplementary=fresh["stress_clear"],
    )
    need(all(type(v) is bool for v in checks.values()))
    screens = checks["development"] and checks["history"] and checks["fresh"]
    pending = list(admission.REQUIRES)
    for k, v in checks.items():
        if not v:
            pending.append("OFFLINE_" + k.upper() + "_REVIEW_REQUIRED")
    return dict(
        **plan.safety(),
        reader_screen=screens,
        primary_screen=screens and checks["edits"],
        checks=checks,
        independent_people_verified=False,
        independent_physical_failure_domains=False,
        external_persistent_signer=False,
        remote_rollback_fence=False,
        live_four_arm_transport_verified=False,
        prices_and_all_reservations_current=False,
        new_calibration_permission=False,
        causal_model_gain_measured=False,
        computed_with_model=False,
        requirements=pending,
        formal_requires=list(admission.FORMAL),
    )


def proposal():
    """Report historical estimates without enabling a request or implying current prices."""
    info = admission.cost_plan()
    quote = info["quote"]
    return dict(
        study="P23_PROPOSAL_ONLY",
        status=quote["status"],
        authorized=False,
        official_flash_only=info["official_flash_only"],
        model=quote["model"],
        price_archive=quote["quote_checked_in_old_plan"],
        must_reprice=quote["must_reprice"],
        sessions=quote["sessions"],
        scenarios=quote["examples"],
        cap_usd=quote["cumulative_cap"],
        pilot_subcap_usd=quote["calibration_subcap"],
        reserve_usd=quote["request_reservation"],
        max_settled_plus_open_before_next_usd=info["max_before_one_more_reservation"],
        concurrent=quote["limits"]["concurrent"],
        automatic_retries=quote["automatic_retries"],
        approved_positions=0,
        outstanding_risk=info["outstanding_risk"],
    )


def report(mode):
    need(mode in ("review", "plan"))
    exact(signature(), STAMP, "EVIDENCE")
    previous = plan.inherited()
    evidence.design()
    dev = evidence.development()
    fresh = evidence.confirmations(MAIN, AUXILIARY)
    edits = evidence.study(EDITS, PREFIXES)
    second = follow.review(LINKS, REVISED, STRESS)
    result = dict(
        **controls(dev, fresh, edits),
        evidence=STAMP,
        predecessor=previous["evidence"],
        reader=lock.READER,
        controller=policy.CONTROLLER,
        retained_offline={
            k: previous["offline"][k]["positions"] for k in ("practice", "study")
        },
        development=dev,
        confirmation=fresh,
        edits=edits,
        revision=second,
        revision_screen=second["checks"]["retained"],
    )
    for gate in ("ranking", "handover", "stress"):
        if not second["checks"][gate]:
            result["requirements"].append("REVISION_" + gate.upper() + "_REVIEW_REQUIRED")
    result["requirements"].append("INDEPENDENT_EDIT_TEST_OF_SELECTED_READER")
    if mode == "plan":
        result["proposal"] = proposal()
    exact(signature(), STAMP, "DRIFT")
    return result


def sanitized(value):
    """Only export short identifiers, counts and digests. Reject paths and free text."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (tuple, list)):
            stack.extend(item)
        elif type(item) is str:
            need(re.fullmatch(r"[a-zA-Z0-9._-]{1,160}", item), "REDACTION")
        else:
            need(type(item) in (int, bool, type(None)), "REDACTION")
    data = raw(value)
    scan(data)
    return data


def publish(reply):
    for key, expected in plan.safety().items():
        exact(reply[key], expected)
    return sanitized(reply).decode("ascii")


def main():
    try:
        disconnected()
        (mode,) = sys.argv[1:]
        output = publish(report(mode))
    except Exception:
        print('{"status":"INVALID","authorized":false}')
        return 1
    print(output)
    return 2 if mode == "review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
