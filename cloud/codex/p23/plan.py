"""Pre-observation allocation. No provider, spending capability, credential or account."""

from collections import Counter

from cloud.codex.p21.core import HASH, digest, exact, need
from cloud.codex.p22 import proposal

BASELINE = "0a74e9a81cb004fa89e915840759f0854748a083"
PRIOR = "d597d2f421fc2427a809431312249498b6619aaa5c96b47dda82951336c1112a"
DESIGN = {
    "pdf": "25cd224ab7277a1a125671ffff01653ab010c11229751406e0284740178753f0",
    "xlsx": "7496974391ab5a0faa6573751f37e6b786792f5b2ac5c96123cb131e58c196be",
    "docx": "124e51d8c33b2496cf30df3144aec8c3bd0b293cff51d1e3349de7e1a41472a6",
}
PROJECTS = {
    "cachetools": "5.5.2",
    "more-itertools": "10.6.0",
    "tinydb": "4.8.2",
    "toolz": "1.0.0",
}
PRACTICE = {"boltons": "24.1.0", "tomlkit": "0.13.2"}
SCOPES = ("DMMD", "MDDM", "DMDM", "MDMD")
ARMS = "NGVB"
BATCHES = {"practice": 8, "study": 64}
ROUND = 5000000
DOMAIN = "cairn-p23-rehearsal-only"
LIMITS = {
    "requests": 24,
    "request_bytes": 131072,
    "reply": 2048,
    "output": 24576,
    "changes": 32,
    "checks": 2,
    "seconds": 1200,
    "context_bytes": 3672,
    "retries": 0,
}


def assignment(seed):
    need(isinstance(seed, str) and HASH.fullmatch(seed))
    return sorted(PROJECTS, key=lambda k: digest([DOMAIN, ROUND, seed, k, PROJECTS[k]]))


def schedule(batch):
    need(batch in BATCHES, "BATCH")
    warm, full = proposal.design()
    result = []
    for i, p in enumerate(warm if batch == "practice" else full, 1):
        practice = batch == "practice"
        project = p["example"] + 4 if practice else p["project"]
        step = 1 if practice else p["step"]
        arm = p["arm"]
        scope = ("D" if project == 5 else "M") if practice else SCOPES[project - 1][step - 1]
        result.append(
            dict(batch=batch, number=i, project=project, step=step, arm=arm, scope=scope)
        )
    exact(len(result), BATCHES[batch])
    return result


def validate(batch, rows):
    exact(rows, schedule(batch), "ORDER")
    exact(len(set(digest(r) for r in rows)), len(rows))
    for a in ARMS:
        cells = [r for r in rows if r["arm"] == a]
        exact(Counter(r["scope"] for r in cells), dict(D=len(rows) // 8, M=len(rows) // 8))
        if batch == "study":
            for k in ("project", "step"):
                for i in range(1, 5):
                    exact(
                        sorted((r["number"] - 1) % 4 for r in cells if r[k] == i),
                        list(range(4)),
                    )
    return digest([DOMAIN, batch, rows])


def policy(cell):
    need(type(cell["number"]) is int and 1 <= cell["number"] <= BATCHES[cell["batch"]])
    exact(cell, schedule(cell["batch"])[cell["number"] - 1])
    memory = cell["arm"] in "GB"
    verify = cell["arm"] in "VB"
    return dict(
        memory=memory,
        verification=verify,
        context=LIMITS["context_bytes"] if memory else 0,
        checks=LIMITS["checks"] if verify else 0,
    )
