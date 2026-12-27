"""Frozen case selection before observing retrieval. No network or test execution."""

import hashlib
import json
import re

DATASET = "c104f840cc67f8b6eec6f759ebc8b2693d585d4a"
PARQUET = "a45b1fe4e2f0c8390b2b2938ac83e92ed5979000856808f3679c07812e9e6dcd"
PLAN = "c93936828c82e9d2aa64d39b269d2d14e326d5d43056ee5e998f2c213d161dc8"
MODULES = ("db/models", "db/migrations", "contrib/admin", "core", "forms", "utils")
LABEL = re.compile(r"(test\w*) \(([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+)\)")
EXCLUDE = re.compile(
    r"security|csrf|password|denial.of.service|encryption|vulnerab|injection|authentication|XSS|exploit",
    re.I,
)
PATCH = re.compile(r"^diff --git a/[^ ]+ b/(.+)$", re.M)
SQL = """select instance_id,patch,test_patch,FAIL_TO_PASS,PASS_TO_PASS,
version,base_commit,problem_statement from tasks
where repo='django/django' and version>='4.0' order by instance_id"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def candidates(rows):
    for uid, patch, checks, failing, passing, version, base, text in rows:
        paths, tests = PATCH.findall(patch), PATCH.findall(checks)
        if (
            len(paths) != 1
            or not paths[0].endswith(".py")
            or not tests
            or any(not t.startswith("tests/") for t in tests)
            or any(tag in patch for tag in ("new file mode", "rename to", "deleted file mode"))
            or len(text.strip().encode()) > 24000
            or EXCLUDE.search(text)
        ):
            continue
        group = next((g for g in MODULES if paths[0].startswith("django/" + g + "/")), None)
        failed = json.loads(failing)
        eligible = [s for s in json.loads(passing) if LABEL.fullmatch(s)]
        if (
            not group
            or not failed
            or not eligible
            or not all(LABEL.fullmatch(s) for s in failed)
        ):
            continue
        controls = sorted(eligible, key=lambda x: digest(x.encode()))[:2]
        yield dict(
            identity=uid,
            group=group,
            base=base,
            text=text.strip(),
            version=version,
            solution=patch,
            checks=checks,
            target=paths[0],
            failed=failed,
            controls=controls,
        )


def select(rows):
    material = list(candidates(rows))

    def key(r):
        return digest(b"Cairn-2.0-Django-v1\0" + r["identity"].encode())

    chosen = [
        r
        for group in MODULES
        for r in sorted((r for r in material if r["group"] == group), key=key)[:4]
    ]
    identities = [[r["group"], r["identity"], r["base"]] for r in chosen]
    require(
        digest(json.dumps(identities, separators=(",", ":")).encode()) == PLAN,
        "Wrong selection",
    )
    require(
        len(chosen) == len({r["base"] for r in chosen}) == 24, "Incomplete or repeated cases"
    )
    require(sum(len(r["failed"]) for r in chosen) == 29, "Missing regression labels")
    require(len({r["target"] for r in chosen}) == 21, "Changed targets")
    return chosen


def has_path(text):
    return bool(re.search(r"[a-zA-Z/_.-]+\.py\b", text))
