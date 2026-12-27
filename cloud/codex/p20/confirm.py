"""Independent follow-up selection. No Django issues and no in-scope target filtering."""

import json
import re

from .selection import EXCLUDE, PATCH, digest, has_path, require

PLAN = "84e51a2d6decea7878e0fe12e20f6951a800b6bade6ab5d62da4e773ea570fdf"
ROOTS = {
    "astropy/astropy": "astropy",
    "matplotlib/matplotlib": "lib/matplotlib",
    "pydata/xarray": "xarray",
    "pytest-dev/pytest": "src",
    "scikit-learn/scikit-learn": "sklearn",
    "sphinx-doc/sphinx": "sphinx",
}
SQL = """select repo,instance_id,patch,test_patch,FAIL_TO_PASS,version,base_commit,
problem_statement from tasks where repo!='django/django' order by instance_id"""
SYMBOL = re.compile(r"(?<![a-zA-Z0-9_])(?:[a-zA-Z][a-zA-Z0-9]*_)+[a-zA-Z0-9_]+(?!\w)", re.ASCII)


def production(path):
    return (
        path.endswith(".py")
        and not set(path.split("/")).intersection({"test", "tests", "testing"})
        and not path.split("/")[-1].startswith("test_")
    )


def eligible(rows):
    for repo, uid, patch, checks, failed, _version, base, text in rows:
        paths = PATCH.findall(patch)
        text = text.strip()
        if (
            repo in ROOTS
            and len(paths) == 1
            and production(paths[0])
            and checks
            and json.loads(failed)
            and not any(
                tag in patch for tag in ("new file mode", "rename to", "deleted file mode")
            )
            and 0 < len(text.encode()) <= 24000
            and not EXCLUDE.search(text)
            and not has_path(text)
            and "\n" in text
            and SYMBOL.search(text)
        ):
            yield dict(project=repo, identity=uid, base=base, target=paths[0], text=text)


def select(rows):
    pool = list(eligible(rows))

    def key(case):
        return digest(b"Cairn-2.0-narrative-v1\0" + case["identity"].encode())

    selected = [
        c
        for project in ROOTS
        for c in sorted((v for v in pool if v["project"] == project), key=key)[:4]
    ]
    ids = [[c["project"], c["identity"], c["base"]] for c in selected]
    require(digest(json.dumps(ids, separators=(",", ":")).encode()) == PLAN, "Wrong selection")
    require(
        len(selected) == len({c["base"] for c in selected}) == 24
        and len({(c["project"], c["target"]) for c in selected}) == 22,
        "Incomplete selection",
    )
    return selected
