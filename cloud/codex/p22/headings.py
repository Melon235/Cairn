"""Development replay on the 30 already published T issues. No client or file-open claims."""

import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cairn.dsh_exports import parse_source, symbol_groups
from cairn.dsh_history import _select
from cairn.dsh_recall import Recall
from cairn.dsh_search import focus
from cairn.safety import MAX_FILE
from cairn_continuity import reports
from cloud.codex.p20.blind import acquire
from cloud.codex.p21.core import digest, disconnected, exact, load, need, raw, sha

from . import archive, candidate, field, lab, selection

REVISIONS = {
    "T": (
        "7d345e96cdb2e6eb799a1143d0bf85bd176db3c1",
        "47677892cca03af328413d6fedef2415a059ac41fa510a7f8d30d6f4ab6fb44c",
    ),
    "I": (
        "284970359974dfb8af45a2b94e43ab05900abb28",
        "c1bba517f56c7ecde9a27302319b89b107883729287ff44aa1e852611b09b9a7",
    ),
    "F": (
        "e749429dc6c36de46e2885c3df36bad3bb31cd2a",
        "9ad90ee1766fb7c135e5c7237836b4ce143ca59220cb30d8421c04efd713f887",
    ),
}


def previous(stage):
    # Only load one hash-pinned, project-authored Python file from each earlier version.
    commit, expected = REVISIONS[stage]
    archive.git("merge-base", "--is-ancestor", commit, "HEAD")
    blob = archive.git("cat-file", "blob", commit + ":src/cairn_continuity/reports.py")
    exact(sha(blob), expected)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        path = Path(tmp) / "registered.py"
        path.write_bytes(blob)
        spec = importlib.util.spec_from_file_location("registered_" + stage, path)
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        return old


def locators(tree):
    # Use exactly the declaration and source fields consumed by rank(). This
    # deliberately omits issue history, package entry points and database access.
    facts = []
    for name, content in sorted(tree.items()):
        if len(content) > MAX_FILE:
            continue
        parsed = parse_source(content)
        if parsed is None:
            continue
        lines = _select(symbol_groups(parsed, name))[0]
        if not lines:
            continue
        ref = SimpleNamespace(kind="code", path=name, content_sha256=sha(content))
        facts.append(
            SimpleNamespace(memory_id=name, title=name, body="\n".join(lines), sources=[ref])
        )
    return facts


def projected(root, facts, text, old):
    # The target is not passed into any of the retrieval functions.
    result = {}
    for tag, reader in [*old.items(), ("J", reports)]:
        data = reader.intent(text)
        need(data.report or data.names or getattr(data, "excluded", False))
        extra = [text] if tag == "T" else []
        _, ranked = reader.choices(root, facts, *extra, data, ())
        result[tag] = [v.record.title for v in ranked[:3]]
    return result


def paired(rows, baseline, method):
    original = [r[baseline] for r in rows]
    changed = [r[method] for r in rows]
    counts = {}
    for depth in (1, 3):
        a = {i for i, v in enumerate(original) if 0 < v <= depth}
        b = {i for i, v in enumerate(changed) if 0 < v <= depth}
        counts[str(depth)] = dict(hits=len(b), gained=len(b - a), lost=len(a - b))
    return counts


def summarize(rows):
    known = load(lab.HERE / "recheck.json")
    exact([r["n"] for r in rows], list(range(1, 31)))
    for r, original in zip(rows, known["rows"], strict=True):
        exact(sorted(r), ["F", "I", "J", "T", "n"])
        need(all(type(r[key]) is int and 0 <= r[key] <= 3 for key in ("T", "F", "I", "J")))
        exact(r["T"], original["candidate"]["rank"], "MATERIALIZATION_DRIFT")
    return {
        name: {tag: paired(block, "T", tag) for tag in ("T", "F", "I", "J")}
        for name, block in (("django", rows[:12]), ("packages", rows[12:]))
    }


def study():
    cases = selection.locked(acquire.BASE)
    old = {k: previous(k) for k in REVISIONS}
    rows = []
    for n, case in enumerate(cases, 1):
        path = field.SUBJECTS / f"{n:02d}"
        item, tree, _ = field.subject(path, n)
        exact([item["project"], item["task"]], [case["project"], case["text"]])
        text = focus(Recall(task=item["task"], details=True, max_bytes=3672).task)
        views = projected(path / "code", locators(tree), text, old)
        target = case["target"]
        rows.append(
            dict(
                n=n,
                **{
                    tag: paths.index(target) + 1 if target in paths else 0
                    for tag, paths in views.items()
                },
            )
        )
    return dict(development=True, clients=0, results=summarize(rows), rows=rows)


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("score", "audit"))
    exact(sha((lab.HERE / "candidate.json").read_bytes()), candidate.REGISTERED)
    exact(
        sha(Path(reports.__file__).read_bytes()),
        "4addd1d306d8956b85afa549004a1138d210c462e348f2ef52b3ea2036dc3b2a",
    )
    data = study()
    if mode == "audit":
        exact(data, load(lab.HERE / "headings.json"))
        print("HEADINGS", digest(data), flush=True)
    else:
        print(raw(data).decode())


if __name__ == "__main__":
    lab.isolated(main)
