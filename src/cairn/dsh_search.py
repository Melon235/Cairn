"""Local, bounded multi-intent ranking inside Cairn's trusted retrieval scope."""

import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import zip_longest
from pathlib import Path
from typing import Any

from .dsh_consumers import Call, consumers
from .dsh_delivery import MAX_EXTRA, LocatorVerifier, narrow_changes, parent_flow, revisions
from .dsh_exports import MAX_LOCATOR_BYTES
from .dsh_exports import SYMBOL as _SYMBOL
from .dsh_history import HISTORY_TAG
from .dsh_syntax import Votes, syntax
from .evidence import (
    Evidence,
    EvidenceRetrievalPort,
    SectionSource,
    TrustedRetrievalScope,
    markdown,
    rule_echo,
)
from .models import MANDATORY, MemoryRecord
from .safety import digest

_STOP = frozenset(
    "the and are for with from this that has have does its use when only should also into "
    "not new add set get tests test python run file files code task change changes "
    "existing fix need work your any all can must will without you before after source "
    "please verify implement ensure check using make support update behavior expected "
    "repository project relevant current return already first now following then related".split()
)
_NAME = re.compile(r"[^\W\d]\w*")
_PY_PATH = re.compile(r"(?<![\w/])(?:[\w.-]+/)*[\w-]+\.pyi?\b")
_CJK = re.compile(r"[\u3400-\u9fff]+")
_LINE = re.compile(r"^([a-f0-9]{40}) ")
_SEP = re.compile(
    r"(?:[\n;；。]+|\s+(?:and|then|also)\s+|同时|以及|(?:^|\s)\d+[.)、]\s+)", re.I
)
_MAX_INTENTS = 6
_MAX_EXCERPT = 420

# Keep the problem itself verbatim. Exclude separate blocks only on a strong
# workflow signal. A mention of tests, sessions or commands alone is not one.
_WORKFLOW = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        r"\b(?:work independently|one session|working directory|this checkout|clean checkout)\b",
        r"\b(?:no network|git metadata|no installs?|do not (?:edit|commit|push)|no commits?)\b",
        r"\b(?:run|use|execute) (?:the |this |your )?(?:following |exact |test |final |new )*(?:tests?|commands?|suite)\b",
        r"\b(?:report (?:the|any|your)|remaining (?:failures|limitations)|budget your|scratch files)\b",
        r"\b(?:minimum regression|test labels|test run|test runner|regression command)\b",
        r"(?:独立完成|不得联网|禁止联网|无需提问|不要提交)",
        r"(?:最低回归|执行命令|汇报结果|报告测试)",
    )
)
_COMMAND = re.compile(
    r"^(?:\$\s+)?(?:check|pytest|python3? -m (?:unittest|pytest)|make test|npm test)\s+"
    r"[-./\w :]+$",
    re.ASCII,
)
_QUALIFIED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){1,12}\b")


def focus(task: str, explicit: tuple[str, ...] = ()) -> str:
    """A search view only. Neither scope, user content nor required checks are changed."""
    if explicit:
        return "\n".join(explicit)[:32768]
    kept: list[str] = []
    skipping = False
    for part in re.split(r"\n\s*\n", task):
        text = part.strip()
        if not text:
            continue
        if kept and sum(bool(regex.search(text)) for regex in _WORKFLOW) >= 2:
            skipping = True
            continue
        if skipping and _COMMAND.fullmatch(text):
            continue
        kept.append(text)
        skipping = False
    return "\n\n".join(kept) or task


def _aliases(tokens: list[str]) -> list[str]:
    """Light plural matching, without changing the import tokenizer or short identifiers."""
    return tokens + [
        term[:-1]
        for term in tokens
        if len(term) >= 5
        and term.isascii()
        and term.isalpha()
        and term.endswith("s")
        and not term.endswith(("ss", "us", "is"))
    ]


def terms(text: str) -> list[str]:
    """Retain short code names with a casing/quote/qualified-name signal."""
    out: list[str] = []

    def path(hit: re.Match[str]) -> str:
        # Keep the exact path and filename. A shared parent or the suffix
        # alone should never make a different file a hit for a missing path.
        full = hit[0].removeprefix("./")
        name = full.rpartition("/")[2]
        if name != full:
            out.append(full.casefold())
        out.append(name.casefold())
        return " " + name.rpartition(".")[0] + " "

    text = _PY_PATH.sub(path, text)
    for run in _CJK.findall(text):
        out.extend(run[i : i + 2] for i in range(len(run) - 1))
    text = _CJK.sub(" ", text)
    for found in _NAME.finditer(text):
        token = found[0]
        if len(token) > 120:
            continue
        if len(token) < 3:
            previous = text[found.start() - 1] if found.start() else ""
            quoted = previous == "." or (
                previous in {"`", "'", '"'} and text[found.end() :].startswith(previous)
            )
            if (
                quoted
                or token.isupper()
                or (
                    token[0].isupper()
                    and (
                        token != "In"
                        or not re.match(
                            r"\s+(?:this|the|an?|order|addition|our|your)\b",
                            text[found.end() :],
                        )
                    )
                )
            ):
                out.append(token.casefold())
            continue
        if short := re.search(r"__([A-Za-z]{1,2})$", token):
            out.append(short[1].casefold())
        words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", token).replace("_", " ").split()
        if len(words) > 1 or "_" in token:
            words.append(token)
        out.extend(w.casefold() for w in words if len(w) > 2 and w.casefold() not in _STOP)
    return out


def intents(task: str, explicit: tuple[str, ...] = ()) -> tuple[frozenset[str], ...]:
    parts = explicit or tuple(_SEP.split(task))
    unique = list(dict.fromkeys(frozenset(terms(part)) for part in parts))
    unique = [q for q in unique if q]
    if len(unique) > _MAX_INTENTS:
        unique[_MAX_INTENTS - 1 :] = [frozenset().union(*unique[_MAX_INTENTS - 1 :])]
    return tuple(unique)


@dataclass
class _Search:
    queries: tuple[frozenset[str], ...]
    idf: dict[str, float]
    average: float

    @classmethod
    def build(cls, queries: tuple[frozenset[str], ...], corpus: list[list[str]]) -> "_Search":
        selected = set().union(*queries)
        counts = Counter(t for doc in corpus for t in set(doc) & selected)
        n = len(corpus)
        return cls(
            queries,
            {t: math.log((n + 1) / (1 + count)) + 0.1 for t, count in counts.items()},
            max(1.0, sum(map(len, corpus)) / max(1, n)),
        )

    def scores(self, tokens: list[str], names: set[str] | None = None) -> list[float]:
        counts = Counter(tokens)
        for name in sorted(names or ()):
            counts.setdefault(name, 1)
        k = 1.2 * (0.25 + 0.75 * len(tokens) / self.average)
        weights = {
            t: self.idf[t] * count * 2.2 / (count + k) + (4 if names and t in names else 0)
            for t, count in counts.items()
            if t in self.idf
        }
        return [sum(weight for t, weight in weights.items() if t in q) for q in self.queries]


def _queries(
    query: str, explicit: tuple[str, ...], paths: set[str]
) -> tuple[frozenset[str], ...]:
    if not explicit and _PY_PATH.fullmatch(query.strip()) and "/" in query:
        return (frozenset({query.strip().removeprefix("./").casefold()}),)
    groups = intents(query, explicit)
    # The common package root is not an identifier signal. Keep exact file
    # mentions and find the most specific existing module for qualified names,
    # even when the requested symbol has not been added to that module yet.
    roots = Counter(p.partition("/")[0].casefold() for p in paths if "/" in p)
    common = {root for root, n in roots.items() if n >= 3 and n * 2 >= len(paths)}
    modules: dict[str, set[str]] = {}
    for match in _QUALIFIED.finditer(query):
        names = match[0].split(".")
        if names[-1] in ("py", "pyi"):
            continue
        for end in range(len(names), 0, -1):
            module = "/".join(names[:end])
            found = {module + ".py", module + "/__init__.py"} & paths
            if found:
                modules.setdefault(match[0].casefold(), set()).update(
                    p.casefold() for p in found
                )
                break
    result = []
    for group in groups:
        selected = set(_aliases(list(group - common)))
        for name, matched in modules.items():
            if set(terms(name)) <= group:
                selected.update(matched)
        if selected:
            result.append(frozenset(selected))
    return tuple(result)


def _history(record: MemoryRecord) -> bool:
    return (
        record.kind == "IMPLEMENTATION_FACT"
        and record.scope.concepts == (HISTORY_TAG,)
        and len(record.sources) == 1
        and record.sources[0].path == record.title
        and not record.conditions
        and not record.exceptions
    )


def _symbols(record: MemoryRecord) -> set[str]:
    return {
        name.casefold()
        for line in record.body.splitlines()
        if (hit := _SYMBOL.match(line))
        for name in hit[1].split(".")
    }


def _rounds(scores: list[list[float]], limit: int) -> list[int]:
    """One best remaining document per intent, with stable source tie breaking."""
    orders = [
        sorted((i for i, s in enumerate(row) if s > 0), key=lambda i: -row[i])
        for row in zip(*scores, strict=True)
    ]
    result: list[int] = []
    picked: set[int] = set()
    for turn in zip_longest(*orders):
        for i in turn:
            if i is not None and i not in picked:
                picked.add(i)
                result.append(i)
                if len(result) == limit:
                    return result
    return result


def _blend(rows: list[list[float]], prior: dict[int, int]) -> list[int]:
    """Keep a separate queue per intent. Fuse ranks, never unrelated score scales."""
    if not prior:
        return _rounds(rows, len(rows))
    fused: list[list[float]] = [[] for _ in rows]
    for row in zip(*rows, strict=True):
        ordered = sorted((i for i, s in enumerate(row) if s), key=lambda i: -row[i])
        ranks = {i: n for n, i in enumerate(ordered, 1)}
        for i, dest in enumerate(fused):
            score = 0.0
            if i in ranks:
                # The Atlas queue is global and only five parents deep.
                # A weak overlap far down an intent must not jump to first
                # solely because another intent retrieved it.
                score = 1 / (2 + ranks[i])
                if i in prior:
                    score += 0.5 / (2 + prior[i])
            dest.append(score)
    return _rounds(fused, len(rows))


def _identifiers(query: str) -> set[str]:
    """A bare prose word may be a verb even when a file defines it."""
    found = set(_PY_PATH.findall(query))
    for hit in _NAME.finditer(query):
        name = hit[0]
        before = query[hit.start() - 1] if hit.start() else ""
        after = query[hit.end() :]
        if (
            query.strip() == name
            or "_" in name
            or any(c.isdigit() or c.isupper() for c in name[1:])
            or (hit.start() > 0 and name[0].isupper())
            or before == "."
            or after.startswith("(")
            or (before in {"`", "'", '"'} and after.startswith(before))
        ):
            found.add(name)
    return found


def _protect(
    order: list[int],
    records: list[MemoryRecord],
    names: list[set[str]],
    model: _Search,
    verifier: LocatorVerifier | None,
    literal: set[str],
) -> dict[int, tuple[str, str]]:
    """Protect direct, current source matches from the ordinary lexical six.

    The independent queue is computed before any Atlas rank is considered.
    Do not use commit messages, aliases, calls or the number of votes as proof.
    """
    if verifier is None or not order:
        return {}
    exact = {name.casefold() for name in literal} & model.idf.keys()
    owners = Counter(name for row in names for name in row & exact)
    anchors: dict[int, tuple[str, str]] = {}
    for i in order[:6]:
        record = records[i]
        if not _history(record) or record.sources[0].kind != "code":
            continue
        path = record.title
        direct = path.casefold() in model.idf
        file = path.rpartition("/")[2].casefold()
        unique = {t for t in names[i] & exact if owners[t] == 1}
        if not (direct or unique):
            continue
        options = []
        for line in record.body.splitlines():
            if (hit := _SYMBOL.fullmatch(line)) and len(line.encode()) <= MAX_LOCATOR_BYTES:
                matched = {t.casefold() for t in hit[1].split(".") if t in literal} & unique
                options.append((line, sum(model.idf[t] for t in sorted(matched))))
        if not options:
            continue
        line, score = max(options, key=lambda option: option[1])
        if not (direct or score or file in unique):
            continue
        if line in verifier.read(path, record.sources[0].content_sha256, record.body):
            reason = "PATH" if direct or file in unique else "SYMBOL"
            anchors[i] = reason, line
    return anchors


def _landmarks(
    order: list[int],
    records: list[MemoryRecord],
    names: list[set[str]],
    model: _Search,
    verifier: LocatorVerifier | None,
    literal: set[str],
    anchors: dict[int, tuple[str, str]],
) -> dict[int, str]:
    """One existing locator per independently named implementation.

    A common commit subject can match every file in a change. Only use names
    from the versioned symbol table or a named file, never the subject. Keep
    rank order for ties. Multiple hits on one name consume just one slot.
    """
    wanted = (set(model.idf) & {term.casefold() for term in literal}) - _STOP
    if verifier is None or len(wanted) < 3:
        return {}
    found: dict[int, str] = {}
    limit = 16
    for i in order:
        if not wanted or limit == 0 or verifier.remaining <= 0:
            break
        matched = names[i] & wanted
        if not matched:
            continue
        record = records[i]
        lines = [line for line in record.body.splitlines() if _SYMBOL.fullmatch(line)]
        options = [
            (line, set(line.partition(":")[0].casefold().split(".")) & matched)
            for line in lines
            if len(line.encode()) <= MAX_LOCATOR_BYTES
        ]
        if not options:
            continue
        line, tokens = max(options, key=lambda pair: sum(model.idf[t] for t in sorted(pair[1])))
        file = record.title.rpartition("/")[2].casefold()
        paths = {record.title.casefold(), file, file.rpartition(".")[0]} & matched
        if not (tokens or paths):
            continue
        if i in anchors:
            found[i] = anchors[i][1]
            wanted -= tokens | paths
            if len(found) == 8:
                break
            continue
        limit -= 1
        if line not in verifier.read(
            record.title, record.sources[0].content_sha256, record.body
        ):
            continue
        found[i] = line
        wanted -= tokens | paths
        if len(found) == 8:
            break
    # A narrow query keeps the ordinary ranking and full excerpts.
    return found if len(found) >= 3 else {}


def _excerpt(record: MemoryRecord, model: _Search, cues: Votes) -> str:
    if not _history(record):
        return record.body
    lines = record.body.splitlines()
    scores = []
    for line in lines:
        symbol = _SYMBOL.match(line)
        names = {name.casefold() for name in symbol[1].split(".")} if symbol else set()
        scores.append(
            model.scores(
                _aliases(terms(_LINE.sub("", line).replace(" | tests touched: ", " "))), names
            )
        )
        if symbol:
            leaf = symbol[1].split(".")[-1].casefold()
            for j, group in enumerate(model.queries):
                if line in cues:
                    scores[-1][j] += cues[line][j]
                if len(leaf) < 3 and leaf in group:
                    scores[-1][j] += 40
    symbols: list[str] = []
    changes: list[str] = []
    for i in _rounds(scores, 16):
        line = lines[i]
        if _LINE.match(line):
            if len(changes) < 2:
                changes.append(line)
        elif len(symbols) < 6:
            symbols.append(line)
    # Keep full commit IDs internally. Only the compact display shortens them.
    if not symbols and not changes:
        # A direct filename match can lack any matching symbol or commit.
        # Show only real entry points from this file, never a random commit.
        symbols = [line for line in lines if _SYMBOL.match(line)][:3]
    # Keep whole, highest-ranked locators. A long list of module origins
    # must not silently cost the entire first line of the excerpt.
    while len(symbols) > 1 and len(", ".join(symbols).encode()) > _MAX_EXCERPT:
        symbols.pop()
    return "\n".join([", ".join(symbols), *changes]).strip()


def display(text: str, seen: set[str]) -> tuple[str, set[str]]:
    """Deduplicate only against history actually admitted to the final envelope."""
    out: list[str] = []
    added: set[str] = set()
    for line in text.splitlines():
        hit = _LINE.match(line)
        if hit and hit[1] in seen | added:
            continue
        short = _LINE.sub(lambda m: m[1][:12] + " ", line)
        if len("\n".join([*out, short]).encode()) > _MAX_EXCERPT:
            continue
        out.append(short)
        if hit:
            added.add(hit[1])
    return "\n".join(out), added


def _source_terms(record: MemoryRecord) -> tuple[set[str], list[str]]:
    symbols = _symbols(record)
    file = record.title.rpartition("/")[2].casefold()
    symbols.update({record.title.casefold(), file, file.rpartition(".")[0]})
    tokens = terms(record.title)
    for line in record.body.splitlines():
        tokens.extend(terms(_LINE.sub("", line).replace(" | tests touched: ", " ")))
    tokens.extend(sorted(symbols.difference(tokens)))
    return symbols, _aliases(tokens)


class HistoryTerms:
    """One bound reader, one verified view. No request, rank or body memoization."""

    def __init__(self) -> None:
        self._key = ""
        self._files: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {}
        self.verified: dict[tuple[str, str, str], tuple[str, ...]] = {}
        self._size = 0
        self.reused = 0

    def begin(self, scope: TrustedRetrievalScope, ids: dict[tuple[str, str], int]) -> None:
        key = digest([scope.revision, scope.view_hash, scope.code_fingerprint, list(ids)])
        self.reused = 0
        if key != self._key or not scope.code_fingerprint:
            self._files.clear()
            self.verified.clear()
            self._size = 0
            self._key = key

    def read(self, record: MemoryRecord) -> tuple[set[str], list[str]]:
        entry = self._files.get(record.memory_id)
        if entry is not None:
            self.reused += 1
            return set(entry[0]), list(entry[1])
        symbols, tokens = _source_terms(record)
        # Bound both long names and the overhead of large numbers of short tokens.
        if self._size < 32 * 1024**2 and len(self._files) < 4096:
            size = sum(96 + len(t) * 4 for sequence in (symbols, tokens) for t in sequence)
            if self._size + size <= 32 * 1024**2:
                self._files[record.memory_id] = frozenset(symbols), tuple(tokens)
                self._size += size
        return symbols, tokens


class LocalHistory:
    """Rank only eligible records and published Wiki sections supplied by QueryService."""

    def __init__(
        self,
        explicit: tuple[str, ...] = (),
        atlas: EvidenceRetrievalPort | None = None,
        root: Path | None = None,
        cache: HistoryTerms | None = None,
        *,
        recover: bool = False,
    ) -> None:
        self.recover = recover
        self.root = root
        self.cache = cache
        self.explicit = explicit
        self.atlas = atlas
        self.ranking = "LOCAL_BM25"
        self.semantic = Evidence(reasons=())
        self.prior: dict[str, int] = {}
        self.page_prior: dict[tuple[str, str, str], int] = {}
        self.matches = Evidence()
        self.history: set[str] = set()
        self.hits: dict[str, list[int]] = {}
        self.locators: dict[str, str] = {}
        self.verifier: LocatorVerifier | None = None
        self.protected: dict[str, str] = {}
        self.calls: dict[str, Call] = {}
        self.flow: list[dict[str, Any]] = []
        self.narrow: set[str] = set()
        self.bridges: set[str] = set()

    def retrieve(self, query: str, scope: TrustedRetrievalScope) -> Evidence:
        semantic = self.atlas.retrieve(query, scope) if self.atlas else Evidence(reasons=())
        self.semantic = semantic
        self.flow = parent_flow(semantic.documents)
        self.bridges.clear()
        self.history.clear()
        self.hits.clear()
        rules = {
            (r.memory_id, r.record_version): r.body
            for r in scope.records
            if r.kind in MANDATORY
        }
        records = []
        paths: set[str] = set()
        # A later import may have reused a source byte-for-byte on a new HEAD.
        for r in sorted(scope.records, key=lambda r: (r.created_at, r.memory_id), reverse=True):
            if r.kind in MANDATORY:
                continue
            if _history(r):
                if r.title in paths:
                    continue
                self.history.add(r.memory_id)
                paths.add(r.title)
            records.append(r)
        records.sort(key=lambda r: (r.title, r.record_version))
        sections = [
            SectionSource(page, page.page_version, section)
            for page in scope.pages
            for section in page.sections
            if not rule_echo(
                section.body,
                tuple((r.memory_id, r.record_version) for r in page.references),
                rules,
            )
        ]
        raw_ids = {(r.memory_id, r.record_version): i for i, r in enumerate(records)}
        page_ids = {
            (s.page.page_id, s.version, s.section.section_id): i for i, s in enumerate(sections)
        }
        rank: dict[int, int] = {}
        page_rank: dict[int, int] = {}
        extras: list[int] = []
        wiki_extras: list[int] = []
        if semantic.documents:
            order = semantic.documents[0]["ordering"]
            branch = {"RERANKER": "BGE", "RRF": "RRF", "DENSE": "DENSE"}[order]
            self.ranking = f"ATLAS_{branch}+LOCAL_BM25"
        for position, doc in enumerate(semantic.documents, 1):
            is_wiki = doc.get("document_kind") == "wiki"
            if is_wiki:
                idx = page_ids.get((doc["page_id"], doc["page_version"], doc["section_id"]))
            else:
                idx = raw_ids.get((doc["memory_id"], doc["record_version"]))
            if idx is None:
                continue
            (page_rank if is_wiki else rank).setdefault(idx, position)
            # This pinned BGE provider returns sigmoid(logit). A nonzero
            # value alone admits even very negative matches. Only add a
            # semantic-only lead for a positive logit, never from RRF.
            if doc["ordering"] == "RERANKER" and (doc["scores"].get("rerank_score") or 0) > 0.5:
                (wiki_extras if is_wiki else extras).append(idx)
        self.prior = {records[i].memory_id: position for i, position in rank.items()}
        self.page_prior = {key: page_rank[i] for key, i in page_ids.items() if i in page_rank}
        if self.cache:
            self.cache.begin(scope, raw_ids)
        names: list[set[str]] = []
        content = []
        for record in records:
            if record.memory_id in self.history:
                symbols, tokens = (
                    self.cache.read(record) if self.cache else _source_terms(record)
                )
            else:
                symbols, tokens = set(), _aliases(terms(markdown(record).decode()))
            names.append(symbols)
            content.append(tokens)
        wiki = [
            _aliases(terms(f"{s.page.title} {s.section.title} {s.section.body}"))
            for s in sections
        ]
        groups = _queries(query, self.explicit, paths)
        model = _Search.build(groups, content + wiki)
        ranks = [
            model.scores(tokens, symbols)
            for tokens, symbols in zip(content, names, strict=True)
        ]
        cues = syntax(self.root, [r for r in records if r.memory_id in self.history], groups)
        # An exact path or resolved module remains first in its own intent.
        for i, record in enumerate(records):
            if record.memory_id in self.history:
                for j, group in enumerate(groups):
                    if record.title.casefold() in group:
                        ranks[i][j] += 1000
                    if any(len(t) <= 2 and t in group for t in names[i]):
                        ranks[i][j] += 40
                    marks = cues.get(record.memory_id, {})
                    ranks[i][j] += max((v[j] for v in marks.values()), default=0)
        documents: list[dict[str, Any]] = []
        subjects: set[str] = set()
        deferred: list[dict[str, Any]] = []
        lexical = _rounds(ranks, len(ranks))
        ranked = _blend(ranks, rank) if rank else lexical.copy()
        pages = _blend([model.scores(t) for t in wiki], page_rank)
        allow_extra = bool(groups) and not _PY_PATH.fullmatch(query.strip())
        for queue, prior in ((ranked, rank), (pages, page_rank)):
            for idx, pos in prior.items():
                trace = self.flow[pos - 1]
                trace["lexical"] = idx in queue
                trace["state"] = (
                    "RANK_LIMIT"
                    if idx in queue
                    else "QUERY_GUARD"
                    if not allow_extra
                    else "SEMANTIC_LIMIT"
                    if trace["signal"] == "POSITIVE"
                    else "NO_POSITIVE_SIGNAL"
                )
        # At most one extra BGE lead per channel without a lexical match.
        for sequence, candidates in ((ranked, extras), (pages, wiki_extras)):
            extra = next((i for i in candidates if i not in sequence), None)
            if extra is not None and allow_extra:
                sequence.insert(2, extra)
                positions = rank if sequence is ranked else page_rank
                self.flow[positions[extra] - 1]["state"] = "RANK_LIMIT"
        # The implementation catalog can contain thousands of files. Give
        # independently matching risks, decisions and concepts a place in the
        # bounded candidate set before relation expansion. Never seed from Wiki.
        priority = []
        for kind in ("LESSON", "ARCHITECTURE_DECISION", "DOMAIN_CONCEPT"):
            matching = [i for i in ranked if records[i].kind == kind]
            priority.extend(matching[: 2 if kind == "LESSON" else 1])
        # Resolve explicit modules in the independent lexical order even if
        # another branch found a stronger lead for an earlier clause.
        modules = [
            i
            for i in lexical
            if not self.explicit
            and records[i].memory_id in self.history
            and any(records[i].title.casefold() in group for group in groups)
        ]
        priority.extend(modules)
        # Preserve the best overall match and explicit module priorities.
        # A list of related identifiers may form a single intent, so the
        # intent round-robin alone does not ensure distinct implementations.
        order = list(dict.fromkeys([*modules, *lexical]))
        literal = {name for name in _NAME.findall(query) if name.casefold() in model.idf}
        files = {name.removeprefix("./") for name in _PY_PATH.findall(query)}
        self.verifier = (
            LocatorVerifier(self.root, self.cache.verified if self.cache else None)
            if self.root is not None
            else None
        )
        anchors = _protect(
            order, records, names, model, self.verifier, _identifiers(query) | files
        )
        self.protected = {records[i].memory_id: reason for i, (reason, _) in anchors.items()}
        named = _landmarks(
            order, records, names, model, self.verifier, literal | files, anchors
        )
        calls = consumers(
            query,
            self.root,
            {i: r for i, r in enumerate(records) if r.memory_id in self.history},
            literal,
            order,
        )
        self.calls = {records[i].memory_id: call for i, call in calls.items()}
        named.update({i: c.locator for i, c in calls.items()})
        named.update({i: line for i, (_, line) in anchors.items()})
        self.locators = {records[i].memory_id: line for i, line in named.items()}
        # Named definitions precede incidental matches. Consumers never
        # replace the first three retrieval leads on their own.
        for i in dict.fromkeys(
            [
                *priority,
                *anchors,
                *ranked[:1],
                *(j for j in named if j not in calls),
                *ranked[:3],
                *calls,
                *ranked,
            ]
        ):
            record = records[i]
            snippet = _excerpt(record, model, cues.get(record.memory_id, {}))
            if i in named:
                # Keep the verified locator even if a long list of symbols
                # would exceed the per-excerpt byte cap.
                head, _, tail = snippet.partition("\n")
                if named[i] in head.split(", ") and len(head.encode()) > _MAX_EXCERPT:
                    snippet = "\n".join((named[i], tail)).strip()
                elif named[i] not in head.split(", "):
                    snippet = named[i] + "\n" + snippet
            target = documents
            if record.memory_id in self.history and snippet:
                visible, commits = display(snippet, subjects)
                # Rank duplicate-only hits after independent leads. Keep them
                # available if the preferred entry does not fit the final budget.
                if not visible:
                    target = deferred
                subjects.update(commits)
            self.hits[record.memory_id] = [n for n, s in enumerate(ranks[i], 1) if s > 0]
            target.append(
                {
                    "memory_id": record.memory_id,
                    "record_version": record.record_version,
                    "content": snippet,
                    "ordering": self.ranking if i in rank else "LOCAL_BM25",
                }
            )
            if len(documents) == 12:
                break
        # Keep a bounded set of related files available for delivery. A shared
        # revision is verified again against actual visible evidence in _assemble.
        self.narrow = (
            narrow_changes(records, self.history)
            if self.recover and (deferred or rank)
            else set()
        )
        reserve = []
        for doc in deferred if self.recover else []:
            changes = revisions(doc["content"])
            if len(changes) >= 2 or self.narrow.intersection(changes):
                reserve.append(doc)
        if self.recover and allow_extra and rank and documents:
            presented = {r["memory_id"] for r in documents + deferred}
            eligible = {d["memory_id"] for d in documents if self.hits[d["memory_id"]]}
            admitted_revisions = {
                rev
                for source in records
                if source.memory_id in eligible and source.memory_id in self.history
                for rev in revisions(source.body)
            }
            for idx, pos in rank.items():
                record = records[idx]
                mid = record.memory_id
                if mid in presented or mid not in self.history:
                    continue
                flow = self.flow[pos - 1]
                if flow["lexical"] or (
                    flow["signal"] == "UNSCORED"
                    and semantic.documents[pos - 1]["ordering"] != "DENSE"
                ):
                    continue
                shared = admitted_revisions.intersection(revisions(record.body))
                if len(shared) < 2 and not self.narrow.intersection(shared):
                    continue
                # A vector neighbour or non-positive logit alone is insufficient.
                # Only an anchored same-change link may expose a short locator.
                self.bridges.add(mid)
                self.hits[mid] = []
                reserve.append(
                    dict(
                        memory_id=mid,
                        record_version=record.record_version,
                        content="",
                        ordering=self.ranking,
                    )
                )
        reserve.sort(key=lambda d: self.prior.get(d["memory_id"], 6))
        selected = (documents + deferred)[:12]
        selected.extend([d for d in reserve if d not in selected][:MAX_EXTRA])
        for d in selected:
            if position_in_flow := self.prior.get(d["memory_id"]):
                self.flow[position_in_flow - 1]["state"] = "PACK_LIMIT"
        for idx in pages[:3]:
            if position_in_flow := page_rank.get(idx):
                self.flow[position_in_flow - 1]["state"] = "PACK_LIMIT"
        self.matches = replace(
            semantic,
            documents=tuple(selected),
            wiki=tuple(sections[i].context() for i in pages[:3]),
        )
        return self.matches
