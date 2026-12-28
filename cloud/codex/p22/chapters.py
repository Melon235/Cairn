"""Four controlled trajectories over exact, scoped Python sources from Cairn history."""

import base64

from cloud.codex.p21.core import digest, exact, sha

REVISIONS = [
    "5bb9c71311c7bcf6ed6e4012bda1fbd27d32df68",
    "342f5c20162f7a0abc553193ffb4e3b1b5d86cfc",
    "eb2ab95fc2659440eef3972953fec402ff36f5a0",
    "3847e0213bd1e41cb7ab36442eabf59c411851fc",
]
TREES = [
    "ac9fd76812909339189ec20e56920220e6808b6f38d89d59c4cd968fb8e6b860",
    "fcf635854d2d16eb6f06169ee5a79ac4111287fb2c93bec3ac60b7a1e70e019c",
    "404fc8e53e4416ca40d2f7103a683d7c6872f5f48bac3a45572295a9175f666a",
    "06f9ed47c3035076d8dff0af3a4996c03a5bcd51c6ef8b226ca13dace5ac5fcb",
]
PATHS = [
    "cairn/history_index/terms.py",
    "cairn/history_index/writer.py",
    "cairn/guided/rank.py",
    "cairn/guided/words.py",
    "cairn/first_contact/__init__.py",
    "cairn/first_contact/manifest.py",
    "cairn/first_contact/select.py",
    "cairn/first_contact/bridge.py",
]
TERMS, _, RANK, _, _, _, SELECT, BRIDGE = PATHS
SIZES = (4, 7, 8, 8)
RESUME = "继续上次的工作"
FOLLOW = "Resume the previous session."
FIRST = "Find rank"
NAMES = ("sequence", "redirect", "uncertain", "implicit")

# Each entry gives the request and the expected first file on this snapshot.
# The review of a delivery describes the NEXT snapshot, never its current grade.
QUESTIONS = {
    "sequence": ((FIRST, RANK), (RESUME, SELECT), (FOLLOW, BRIDGE), (RESUME, SELECT)),
    "redirect": (
        ("Find aliases", TERMS),
        ("请查找 rank 的定义。", RANK),
        ("Find aliases", TERMS),
        ("Find unknown_symbol_zzq", None),
    ),
    "uncertain": ((FIRST, RANK), (RESUME, None), (FOLLOW, None), ("Find narrative", SELECT)),
    "implicit": (
        ("Quartz marmot. Find rank.", RANK),
        ("Finish quartz marmot.", SELECT),
        ("Finish quartz marmot.", BRIDGE),
        ("New topic: quartz marmot.", None),
    ),
}
MODES = {
    "sequence": ("current", "resume", "resume", "resume"),
    "redirect": ("current", "current", "current", "absent"),
    "uncertain": ("current", "ambiguous", "failed", "current"),
    "implicit": ("current", "topic", "topic", "switch"),
}


def decision(line, step):
    """Scripted historical outcomes with no release or administrative authority."""
    if line == "uncertain":
        return ("ACCEPTED" if step == 1 else "FAILED"), None
    return "ACCEPTED", (SELECT, BRIDGE, SELECT)[step - 1]


def check(tree, index):
    exact(sorted(tree), sorted(PATHS[: SIZES[index]]))
    hashes = {p: sha(body) for p, body in tree.items()}
    exact(digest(hashes), TREES[index])
    return hashes


def historical(index, packet):
    values = {p: base64.b64decode(raw, validate=True) for p, raw in packet.items()}
    check(values, index)
    return values
