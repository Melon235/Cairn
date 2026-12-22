"""Rebuild from the isolated start, verifying the public before/after split without a judge."""

import argparse
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

from cairn.code import snapshot
from cairn.dsh_exports import parse_source, symbol_groups
from cairn.dsh_history import collect, package_test
from cairn.git import git
from cairn.safety import MAX_FILE, digest


def verify(folder):
    cfg = json.loads((folder / "freeze.json").read_bytes())
    pub = json.loads((folder / "publication.json").read_bytes())
    repo = (folder / "base").resolve()
    live = snapshot(repo)
    base = cfg["base"]
    assert not live.dirty and live.head_commit == base == pub["head"]
    assert not git(repo, "remote")
    history = collect(
        repo,
        cfg["project"],
        base,
        cfg["source"],
        cfg["tests"],
        cfg["history"],
        package_tests=True,
    )
    assert digest([digest(d) for d in history.drafts]) == pub["facts_sha256"]
    chain = (
        git(repo, "rev-list", "--first-parent", "--max-count=256", base).decode().splitlines()
    )
    assert list(history.commits) == chain and pub["history_sha256"] == digest(chain)
    assert len(history.drafts) == pub["files"] == pub["created"]
    assert len({d.title for d in history.drafts}) == pub["files"]
    counts = Counter()
    groups = {
        label: []
        for label in ("binding", "constant", "constant_only", "large", "without_history")
    }
    for record in history.drafts:
        (source,) = record.sources
        name = record.title
        assert source.kind == "code" and source.path == name and source.code_commit == base
        assert not package_test(name, cfg["source"]) and record.kind == "IMPLEMENTATION_FACT"
        path = repo / name
        assert path.resolve() == path and not path.is_symlink()
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == source.content_sha256
        counts["source_checked"] += 1
        assert len(data) <= MAX_FILE
        key = digest([cfg["project"], name])[:16]
        lines = record.body.splitlines()
        changes = [s for s in lines if re.match("^[a-f0-9]{40} ", s)]
        locators = lines[: len(lines) - len(changes)]
        assert locators + changes == lines and all(s[:40] in chain for s in changes)
        assert len(changes) <= 12
        counts["commit_links"] += len(changes)
        if not changes:
            groups["without_history"].append(key)
        if not locators:
            assert changes
            continue
        tree = parse_source(data)
        assert tree
        definitions, exports, constants = map(set, symbol_groups(tree, name))
        actual = set(locators)
        assert len(actual) == len(locators)
        assert actual <= definitions | exports | constants
        assert sum(len(s.encode()) + 1 for s in actual) <= 12000
        if actual & exports:
            groups["binding"].append(key)
        if actual & constants:
            groups["constant"].append(key)
            if not changes and actual <= constants:
                groups["constant_only"].append(key)
        if len(data) > 384 * 1024:
            groups["large"].append(key)
        counts["definitions"] += len(actual & definitions)
        counts["binding_entries"] += len(actual & exports)
        counts["constant_entries"] += len(actual & constants)
    for label in ("binding", "constant", "large"):
        assert len(groups[label]) == pub[label + "_files"]
    for label in ("binding_entries", "constant_entries"):
        assert counts[label] == pub[label]
    assert len(groups["without_history"]) == pub["symbol_only_files"]
    assert history.oversized_files == pub["oversized_files"]
    assert history.parse_omissions == pub["parse_omissions"]
    assert history.symbol_omissions == pub["symbol_omissions"]
    return dict(
        project=cfg["project"],
        snapshot=live.fingerprint,
        base=base,
        fact_hash=pub["facts_sha256"],
        history_hash=pub["history_sha256"],
        counts=dict(counts),
        **{k: sorted(v) for k, v in groups.items()},
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions")
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    result = verify(args.folder)
    with args.output.open("x") as f:
        json.dump(result, f, sort_keys=True, indent=2)
        f.write("\n")
    print(
        result["project"],
        result["counts"],
        "large",
        len(result["large"]),
        "with constants",
        len(result["constant"]),
    )
