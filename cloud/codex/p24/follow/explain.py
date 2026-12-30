"""Post-score diagnostics, limited to omissions and correct-to-distractor reversals.

Read-only. No alternative scores, assignments, clients, prompts or dispatch.
"""

import ast
import sys
import tempfile
import warnings
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.git import git
from cairn_navigation.repro import _attribute
from cairn_reports import example, ranking
from cloud.codex.p21.core import digest, disconnected, exact, sha
from cloud.codex.p23 import common, rankcheck

from .. import challenge, plan
from .. import review as public
from . import corpus, grade, lock, run, stress
from .review import failures


def position(items, key):
    names = rankcheck.names(items)
    return names.index(key) + 1 if key in names else 0


def identify(hint, goal, other):
    if not hint:
        return "NONE"
    item = hint.lead.record.memory_id
    if item == goal:
        return "TARGET"
    return "DISTRACTOR" if item == other else "OTHER"


def shape(text):
    """Include only structural counts from a bounded, parsed fence. Never evaluate it."""
    code = example.snippet(text)
    if not code:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = example.parse_source(code.encode())
    if tree is None:
        return None
    imported = {
        name.asname or name.name.partition(".")[0]
        for stmt in tree.body
        if isinstance(stmt, ast.Import | ast.ImportFrom)
        for name in stmt.names
    }
    calls = [_attribute(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assignments = [n for n in tree.body if isinstance(n, ast.Assign)]
    packages = [
        i for i, n in enumerate(tree.body) if isinstance(n, ast.Import | ast.ImportFrom)
    ]
    return dict(
        non_simple_assignment=sum(
            len(n.targets) != 1 or not isinstance(n.targets[0], ast.Name) for n in assignments
        ),
        unpack=sum(isinstance(n.targets[0], (ast.Tuple, ast.List)) for n in assignments),
        rebound=sum(
            isinstance(n.targets[0], ast.Name) and n.targets[0].id in imported
            for n in assignments
        ),
        late_import=packages != list(range(len(packages))),
        repeated_binding=sum(len(tree.body[i].names) for i in packages) != len(imported),
        direct=len({c for c in calls if c and c[0] in imported}),
        calls=len(calls),
        other_statements=sum(
            not isinstance(s, ast.Import | ast.ImportFrom | ast.Expr | ast.Assign | ast.Assert)
            for s in tree.body
        ),
        excluded_expressions=sum(
            isinstance(n, ast.Lambda | ast.comprehension | ast.NamedExpr | ast.JoinedStr)
            for n in ast.walk(tree)
        ),
    )


def stages(root, docs, query, original, target, distractor):
    task = focus(query)
    switched = ranking.change_subject(task)
    text = task if switched is None else switched
    subject = ranking.narrative(text)
    hints = ranking.aliases(subject)
    heading = ranking.topics(subject.partition("\n")[0])
    body = ranking.rank(
        root, docs, subject, ranking._related(subject, hints), separate_definitions=True
    )
    ordered = ranking.text_leads(root, docs, subject)
    call = example.imported_call(text)
    choice = example.reference(root, docs, text, ranking.topics(subject))
    final = ranking.place(ordered, choice, heading)
    exact(original["route"], "REPORT")
    exact(rankcheck.names(final[:3]), original["paths"], "ORDER")
    index = position(body, target)
    return dict(
        body=index,
        relative_bps=round(body[index - 1].score * 10000 / body[0].score) if index else None,
        passed_body=bool(position(ranking._eligible(body), target)),
        syntax=shape(text),
        prose=position(ordered, target),
        distractor=position(ordered, distractor),
        visible=position(final[:3], target),
        count=len(final[:3]),
        imported=bool(call),
        local=bool(call and example._local(docs, call)),
        reference=identify(choice, target, distractor),
        supported=original["supported"],
        declared=bool(choice and choice.declared),
        heading=bool(choice and choice.declared & heading),
        distinctive=bool(choice and len(choice.distinct) > 1),
        internal=bool(choice and choice.implementation),
    )


def trace(key, task, label, history, language, receipt):
    from cloud.codex.p21 import delivery

    queries = challenge.variations(task["texts"], language)
    target, other = [sha(label[k].encode()) for k in ("target", "distractor")]
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        git(root, "init", "-q", "-b", "fixture")
        delivery.apply(root, task["files"])
        head = delivery.capture(root, "", 0, "Replay the sealed fixture")
        source = collect(root, "fresh", head, "app", "tests", 1800)
        docs = [rankcheck.Indexed.model_validate(d.model_dump()) for d in source.drafts]
        ids = {d.memory_id for d in docs}
        exact(len(ids), len(docs))
        result = {}
        for name, query in queries.items():
            item, (prior, initial) = stress.pick(root, docs, query)
            if name in plan.STYLES:
                obs = history[name]
                exact([item["route"], prior], [obs["route"], obs["prior_route"]])
                exact(obs["input"], digest(query))
                for reader, paths in (("candidate", item["paths"]), ("initial", initial)):
                    exact(paths, [k for k, _ in obs[reader]["candidates"]])
            result[name] = item
        exact(challenge.sanitize(key, result, label), receipt)
        details = {
            k: stages(root, docs, queries[k], result[k], target, other)
            for k in (*plan.STYLES, "mislabeled")
        }
        delivery.tree(root, task["files"])
        return dict(
            project=key[0],
            case=key[1],
            scope=key[2],
            kind=failures(receipt),
            indexed=target in ids,
            details=details,
        )


def inspect():
    summary = public.follow.review(public.LINKS, public.REVISED, public.STRESS)
    report = public.follow.record("results", public.REVISED)
    pressure = public.follow.record("challenge", public.STRESS, "stress")
    raw = run.execute("cases", lock.IMAGE, audit=True)
    exact(digest(raw), report["inputs"])
    exact(grade.observed(raw), report["rows"])
    labels = corpus.answers()
    pins = corpus.pinned()
    rows = []
    for (key, task), (codes, history), cell in zip(
        corpus.scheduled(), raw["rows"], pressure["rows"], strict=True
    ):
        p, i, scope = key
        exact(key, codes)
        exact([str(p), i, scope], [cell["project"], cell["case"], cell["scope"]])
        if failures(cell):
            language = pins[f"{p}-{i}-{scope}"]["language"]
            rows.append(trace(key, task, labels[key], history, language, cell))
    exact(
        [{k: row[k] for k in ("project", "case", "scope", "kind")} for row in rows],
        summary["diagnostic_cases"],
    )
    lock.verify()
    return dict(main=public.REVISED, stress=public.STRESS, rows=rows)


def main():
    disconnected()
    exact(sys.argv[1:], ["inspect"])
    result = inspect()
    document = public.sanitized(result)
    print(document.decode("ascii"))
    print("EXPLAINED", len(result["rows"]), digest(result))


if __name__ == "__main__":
    common.run(main)
