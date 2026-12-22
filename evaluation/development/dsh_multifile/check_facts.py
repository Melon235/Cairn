"""Rebuild from the isolated start, verifying the public before/after split without a judge."""

import argparse
import ast
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

from cairn.code import snapshot
from cairn.dsh_exports import bindings
from cairn.dsh_history import collect, package_test
from cairn.git import git
from cairn.safety import digest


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
    groups = {"with_binding": [], "binding_only": []}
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
        revisions, definitions, links = [], [], []
        for line in record.body.splitlines():
            if re.match("^[a-f0-9]{40} ", line):
                assert line[:40] in chain
                revisions.append(line[:40])
            elif " [" in line:
                links.append(line)
            else:
                assert re.fullmatch(r"[^:]+:[0-9]+", line)
                definitions.append(line)
        assert len(revisions) <= 12
        counts["commit_links"] += len(revisions)
        counts["without_history"] += not revisions
        if links:
            reconstructed = {
                fact.encode() for fact in bindings(ast.parse(data.decode("utf-8-sig")), name)
            }
            assert len(set(links)) == len(links) and set(links) <= reconstructed
            counts["declared"] += sum(" [__all__" in line for line in links)
            counts["package_imports"] += sum(" [import " in line for line in links)
            key = digest([cfg["project"], name])[:16]
            groups["with_binding"].append(key)
            if not revisions and not definitions:
                groups["binding_only"].append(key)
    assert counts["declared"] + counts["package_imports"] == pub["binding_entries"]
    assert len(groups["with_binding"]) == pub["binding_files"]
    assert counts["without_history"] == pub["symbol_only_files"]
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
        result["project"], result["counts"], "binding-only files", len(result["binding_only"])
    )
