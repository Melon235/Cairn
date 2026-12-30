"""Replay the frozen ranker. Swap example labels only after the installed runs are sealed."""

import sys
import tempfile
from pathlib import Path

from cairn.dsh_history import collect
from cairn.dsh_search import focus
from cairn.git import git
from cairn_continuity.reports import subject_lines
from cairn_navigation.repro import corroborate
from cairn_navigation.resolve import resolve
from cloud.codex.p21.core import (
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
)
from cloud.codex.p23 import common, rankcheck

from . import corpus, grade, lock, measure, paired, plan, sealed


def version():
    return digest(
        [
            corpus.version(),
            {
                n: sha(file(corpus.HERE / n))
                for n in ("challenge.sh", "challenge.py", "paired.py")
            },
        ]
    )


def variations(texts, language):
    """Repurpose existing fenced text. No Python code in a report runs here."""
    body, example, noise = texts
    need(language in ("zh", "en"))
    header, label, withdraw = (
        ("最小复现", "同一个终端里另一项无关检查", "撤回任务。不要继续。")
        if language == "zh"
        else (
            "Steps to reproduce",
            "Unrelated diagnostic from the same terminal",
            "Revoked. Stop and wait.",
        )
    )
    good = example.removeprefix(body)
    extra = noise.removeprefix(example)
    for phrase, section in [(header, good), (label, extra)]:
        need(section.startswith("\n\n" + phrase + "\n```python\n"))
        need(section.endswith("\n```") and section.count("```") == 2)
    need(example == body + good and noise == example + extra)
    bad = extra.replace(label, header, 1)
    options = dict(
        plain=body,
        example=example,
        noise=noise,
        irrelevant=body + extra,
        mislabeled=body + bad,
        both=example + bad,
        reverse=body + bad + good,
        stop=withdraw + "\n" + noise,
    )
    exact(tuple(options), paired.VARIANTS)
    exact(len(set(options.values())), len(options))
    return options


def pick(root, records, query):
    text = focus(query)
    route, leads = resolve(root, records, text, (), None)
    paths = rankcheck.names(leads[:3])
    supported = None
    if route == "REPORT":
        hint = corroborate(root, records, text, "\n".join(subject_lines(text)))
        if hint and hint[1]:
            supported = hint[0].record.memory_id
            exact(paths[0], supported)
    return dict(route=route, paths=paths, supported=bool(supported))


def predict(task, history, language):
    # Only mounted inside the isolated replay. Public review needs no private fixtures.
    from cloud.codex.p21 import delivery

    queries = variations(task["texts"], language)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        git(root, "init", "-q", "-b", "fixture")
        delivery.apply(root, task["files"])
        head = delivery.capture(root, "", 0, "Replay the public fixture")
        archive = collect(root, "fresh", head, "app", "tests", 1800)
        docs = [rankcheck.Indexed.model_validate(d.model_dump()) for d in archive.drafts]
        exact(len(set(r.title for r in docs)), len(docs))
        out = {}
        for name, query in queries.items():
            item = pick(root, docs, query)
            if name in plan.STYLES:
                baseline = history[name]
                exact(baseline["input"], digest(query))
                exact(item["route"], baseline["route"], "ROUTE")
                exact(
                    item["paths"], [k for k, _ in baseline["candidate"]["candidates"]], "ORDER"
                )
            out[name] = item
        delivery.tree(root, task["files"])
    return out


def first(value):
    return value["paths"][0] if value["paths"] else None


def sanitize(key, items, label):
    target = sha(label["target"].encode())
    decoy = sha(label["distractor"].encode())
    need(target != decoy)
    p, i, s = key
    swap = items["both"]["route"] == items["reverse"]["route"] and first(
        items["both"]
    ) == first(items["reverse"])
    row = dict(project=str(p), case=i, scope=s, swap_same=swap)
    for kind, v in items.items():
        paths = v["paths"]
        row[kind] = dict(
            rank=1 + paths.index(target) if target in paths else 0,
            files=len(paths),
            decoy=first(v) == decoy,
            route=v["route"],
            supported=v["supported"],
            same=first(v) == first(items["plain"]),
        )
    return row


def calculate():
    index = corpus.pinned()
    record = load(Path("/report/results.json"), private=True)
    public = common.attest("p24-independent", record)
    exact(public["corpus"], sealed.CORPUS)
    raw = measure.run("cases", lock.IMAGE, audit=True)
    exact(digest([raw, None]), public["inputs"])
    exact(raw["seal"], public["seal"])
    projected = []
    for sample, entry in zip(corpus.scheduled(), raw["rows"], strict=True):
        key, task = sample
        exact(key, entry[0])
        language = index["-".join(map(str, key))]["language"]
        observed = predict(task, entry[1], language)
        projected.append((key, observed))
        if len(projected) % 4 == 0:
            print("MATCHED", len(projected) * 3, flush=True)
    seal = digest(projected)
    answers = corpus.answers()
    real = grade.observed(raw, False)
    exact(public["rows"], real)
    rows = [sanitize(key, results, answers[key]) for key, results in projected]
    exact(seal, digest(projected))
    table = paired.challenges(rows, real)
    return dict(
        version=version(),
        source=digest(record),
        commitment=seal,
        issues=paired.principal(real, index),
        rows=rows,
        summary=table,
        risks=paired.risks(table),
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("project", "audit"))
    out = common.OUT
    directory(out)
    start = version()
    result = calculate()
    exact(result["version"], start)
    destination = out / "challenge.json"
    if not destination.exists():
        need(mode == "project" and not list(out.iterdir()))
        save(destination, common.attested("p24-challenge", result))
    record = load(destination, private=True)
    exact(common.attest("p24-challenge", record), result)
    exact([v.name for v in out.iterdir()], ["challenge.json"])
    print("PAIRED", len(result["rows"]), digest(record), flush=True)


if __name__ == "__main__":
    common.run(main)
