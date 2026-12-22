"""Reproduce a selected cut offline in a new directory, using the sealed GitHub confirmations."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from cairn.code import snapshot
from cairn.git import git
from cairn.safety import canonical

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sample import consider, cut, freeze  # noqa: E402
from seal import project_seal  # noqa: E402

# Only these six paths in the sealed Sphinx tree have Git conversion issues.
# Do not edit user files, the mirror, any index entries, or .gitattributes.
SPHINX_TREE = "5e802f19ca40eaa8461dce35a717b87c5ece75aa"
CONVERTED = (
    "doc/make.bat",
    "sphinx/templates/htmlhelp/project.stp",
    "sphinx/texinputs/make.bat.jinja",
    "tests/roots/test-pycode/cp_1251_coded.py",
)
WRONGENC = ("tests/roots/test-root/wrongenc.inc", "tests/roots/test-warnings/wrongenc.inc")


def stored_bytes(root):
    assert git(root, "rev-parse", "HEAD^{tree}").decode().strip() == SPHINX_TREE
    assert not git(root, "remote")
    paths = (*CONVERTED, *WRONGENC)
    # Restrict this adjustment to a checkout just made by this script.
    assert not git(root, "diff", "--cached", "--name-only", "--no-ext-diff", "--no-textconv")
    for path in paths:
        assert (root / path).resolve() == root / path and (root / path).is_file()
        oid = git(root, "rev-parse", "HEAD:" + path).strip()
        assert git(root, "rev-parse", ":" + path).strip() == oid
        assert oid in (
            git(root, "hash-object", "--no-filters", "--", path).strip(),
            git(root, "hash-object", "--", path).strip(),
        )
    info = root / ".git/info/attributes"
    assert info.resolve() == info
    info.parent.mkdir(exist_ok=True)
    with info.open("x") as out:
        for path in paths:
            out.write(path + " -text !eol !working-tree-encoding\n")
    saved = root.parent / "checkout-conversions"
    saved.mkdir(mode=0o700)
    before = git(root, "ls-files", "--stage", "-z")
    for index, path in enumerate(paths):
        if (
            git(root, "hash-object", "--no-filters", "--", path).strip()
            != git(root, "rev-parse", "HEAD:" + path).strip()
        ):
            (root / path).rename(saved / str(index))
            git(root, "checkout-index", "-u", "--", path)
    assert before == git(root, "ls-files", "--stage", "-z")


def verify_tree(root, project):
    """Compare every regular file and literal symlink to its raw blob without following links."""
    entries = git(root, "ls-tree", "-rz", project["base"]).split(b"\0")[:-1]
    for entry in entries:
        fields, _, name = entry.partition(b"\t")
        mode, kind, oid = fields.split()
        assert kind == b"blob" and mode in (b"120000", b"100644", b"100755")
        path = root / name.decode()
        assert path.parent.resolve() == path.parent
        if mode == b"120000":
            data = os.fsencode(os.readlink(path))
        else:
            assert path.resolve() == path and path.is_file()
            data = path.read_bytes()
        assert (
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest().encode()
            == oid
        )
    assert not git(root, "status", "--porcelain", "--untracked-files=all")
    state = snapshot(root)
    assert not state.dirty and state.head_commit == project["base"]
    print("verified isolated tree", project["project"], len(entries), state.fingerprint)


def rebuild(project, mirror, workspace):
    folder = workspace / project["project"]
    if not mirror.is_dir() or folder.exists() or folder.is_symlink():
        raise ValueError("Supply a Git mirror and an unused output directory")
    manifest = consider(mirror, project["project"], project["tip"], reject=project["rejected"])
    header = freeze(manifest, folder)
    assert all(value == project[k] for k, value in header.items())
    proofs = [
        dict(
            repository=project["repository"],
            merged=True,
            number=r["pr"],
            merged_at=r["merged_at"],
            merge_commit_sha=r["commit"],
        )
        for r in project["cases"]
    ]
    (folder / "confirmed.json").write_bytes(canonical(proofs))
    root = folder / "base"
    proof = cut(mirror, folder, root)
    (folder / "cut.json").write_bytes(canonical(proof))
    assert project_seal(folder) == project
    if project["project"] == "sphinx":
        stored_bytes(root)
    verify_tree(root, project)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions")
    os.umask(0o077)
    frozen = json.loads((HERE / "selection.json").read_bytes())
    choices = {p["project"]: p for p in frozen["projects"]}
    p = argparse.ArgumentParser()
    p.add_argument("project", choices=choices)
    p.add_argument("mirror", type=Path)
    p.add_argument("workspace", type=Path)
    args = p.parse_args()
    rebuild(choices[args.project], args.mirror.resolve(), args.workspace.resolve())
