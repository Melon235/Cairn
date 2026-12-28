"""Public development scenarios. Checkpoints contain commitments and counts only."""

from cloud.codex.p21 import packet
from cloud.codex.p21.core import digest, sha

PRIMARY = "app/main.py"
OTHER = "app/cache.py"
TASK = "Support ledger reconciliation when the monthly export is reopened. Find apply_discount."
FIRST = TASK
CASES = (
    ("zh", "selected", "继续上次的工作", PRIMARY, "PREVIOUS"),
    ("en", "selected", "Continue where we left off.", PRIMARY, "PREVIOUS"),
    ("mixed", "selected", "接着上次做吧", PRIMARY, "PREVIOUS"),
    (
        "implicit",
        "selected",
        "Finish the monthly ledger reconciliation.",
        PRIMARY,
        "CONTINUATION",
    ),
    ("override", "selected", "先查找 refresh_cache。", OTHER, "SYMBOL"),
    ("override_path", "selected", "Read app/cache.py", OTHER, "DIRECT"),
    ("missing", "selected", "Find missing_name", None, "ABSENT"),
    ("unrelated", "selected", "Keep working on volcano eruption alerts", None, "ABSENT"),
    ("weak", "selected", "Finish the monthly recommendations.", None, "ABSENT"),
    ("switch", "selected", "new topic: monthly ledger reconciliation", None, "ABSENT"),
    ("ambiguous", "several", "继续", None, "AMBIGUOUS"),
    ("ambiguous_lookup", "several", "Find refresh_cache", OTHER, "SYMBOL"),
    ("failed", "failed", "Resume the previous session.", None, "ABSENT"),
    ("failed_implicit", "failed", "monthly ledger reconciliation", None, "ABSENT"),
    ("failed_lookup", "failed", "查找 apply_discount", PRIMARY, "SYMBOL"),
)
PROOFS = ("selected", "several", "failed")
GUARDS = (
    "signature_target",
    "scope",
    "turn",
    "group",
    "workspace",
    "project",
    "batch",
    "line",
    "revision",
    "head",
    "dirty",
    "stale",
)
BATCH = "handover"
LINE = "dispatch"


def source(version):
    return {
        packet.MANIFEST: b'[project.scripts]\nmain = "main:main"\n',
        PRIMARY: f"def main(): return apply_discount()\n\ndef apply_discount(): return {version}\n".encode(),
        OTHER: f"def refresh_cache(): return {version + 1}\n".encode(),
    }


def delivery():
    return digest({path: sha(body) for path, body in sorted(source(2).items())})
