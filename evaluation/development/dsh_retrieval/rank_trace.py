"""Post-score local audit. Replay lexical ranks with recorded parent positions, no model.

Only the initial _blend ordering is measured here. A later semantic-only insertion,
priority moves, duplicate handling and packet assembly can change these ranks.
No missing BGE scores are imputed. No label input or network retrieval is needed.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from cairn import dsh_search
from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.evidence import TrustedRetrievalScope
from cairn.index_view import index_view
from cairn.safety import canonical, digest
from cairn.service import MemoryService

sys.path.insert(0, str(Path(__file__).resolve().parent))
from diagnose import inputs, projection, registry  # noqa: E402
from judge import read_jsonl  # noqa: E402


def position(sequence, value):
    return sequence.index(value) + 1 if value in sequence else None


def repeated_from(title, excerpts, earlier):
    """Whether the local excerpt contains only changes also in earlier visible files."""
    text = excerpts.get(title, "")
    own, changes = dsh_search.display(text, set())
    if not own or not changes:
        return []
    sources = {}
    for other in earlier:
        _, seen = dsh_search.display(excerpts.get(other, ""), set())
        for revision in seen:
            sources.setdefault(revision, other)
    if dsh_search.display(text, set(sources))[0] or not changes <= sources.keys():
        return []
    return sorted({sources[r] for r in changes})


def inspect(folder):
    header, cases = inputs(folder)
    controls = read_jsonl(folder / "controls.jsonl")
    identity = json.loads((folder / "run/identity.json").read_bytes())
    service = MemoryService(load(Path(os.environ["CAIRN_CONFIG"])))
    repo = service.bound.repo
    assert Path.cwd() == repo
    state = service.read()
    view = index_view(service.bound, state)
    groups = registry(view)
    assert identity["head"] == state.code.head_commit == header["base"]
    assert not state.code.dirty and identity["snapshot"] == state.code.fingerprint
    assert (
        identity["revision"] == state.revision and identity["fingerprint"] == view.fingerprint
    )
    assert identity["project"] == service.bound.project_id
    # Identical to the frozen LocalHistory index for these unique history paths.
    names = sorted(r.title for r in groups.values())
    assert names == identity["catalog"]
    scope = TrustedRetrievalScope(
        state.revision, view.fingerprint, tuple(groups.values()), state.code.fingerprint
    )
    blend = dsh_search._blend
    excerpt = dsh_search._excerpt
    for case, control in zip(cases, controls, strict=True):
        assert case["id"] == control["id"] and case["task_hash"] == control["task_hash"]
        assert control["revision"] == state.revision and control["head"] == header["base"]
        arm = control["arms"]["rrf_bge"]
        prior = {names.index(p): i for i, p in enumerate(arm["parents"], 1)}
        captured = []

        def observe(rows, original, ranks=prior, snapshots=captured):
            assert not original
            local = blend(rows, original)
            if rows:
                assert len(rows) == len(names)
                snapshots.append((local, blend(rows, ranks)))
            return local

        excerpts = {}

        def remember(record, model, cues, snippets=excerpts):
            result = excerpt(record, model, cues)
            snippets[record.title] = result
            return result

        with (
            patch.object(dsh_search, "_blend", observe),
            patch.object(dsh_search, "_excerpt", remember),
        ):
            display = projection(
                repo,
                scope,
                groups,
                Recall(task=case["task"], details=True),
                identity,
                None,
                False,
            )
        assert digest(display) == control["arms"]["lexical"]["view_sha256"]
        ((lexical, adjusted),) = captured
        yield {
            "id": case["id"],
            "lexical_view_sha256": digest(display),
            "parents": [
                {
                    "path": names[idx],
                    "lexical_rank": position(lexical, idx),
                    "blend_rank": position(adjusted, idx),
                    "visible_rank": position(arm["visible"], names[idx]),
                    "only_shared_changes_with": repeated_from(
                        names[idx],
                        excerpts,
                        [
                            names[i]
                            for i in adjusted[: adjusted.index(idx)]
                            if names[i] in arm["visible"]
                        ],
                    )
                    if idx in adjusted
                    else [],
                }
                for idx in prior
            ],
        }


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(inspect(args.inputs))
    with args.output.open("xb") as out:
        out.writelines(canonical(row) + b"\n" for row in rows)
    print(
        "Lexical hashes reproduced",
        len(rows),
        "parent positions",
        sum(len(x["parents"]) for x in rows),
    )


if __name__ == "__main__":
    main()
