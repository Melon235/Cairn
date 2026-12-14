"""Fixed pre-change source slices for the historical AtlasRAG pilot.

Do not import the solution key here. Rules are hand-annotated before retrieval.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from cairn.git import check_oid, git
from cairn.safety import sha

ROOT = Path(__file__).parent
TASKS = json.loads((ROOT / "tasks.json").read_text())
BUDGET = 12000
REPEATS = 2

T10 = "docs/stages/stage-10-part-iv-application-runtime.md"
T11 = "docs/stages/stage-11-local-application-server.md"
T12 = "docs/stages/stage-12-web-demo-rag-acceptance.md"


@dataclass(frozen=True)
class Span:
    key: str
    start: int
    path: str
    lines: tuple[int, int]
    scope: str
    relates: str = ""
    kind: str = "ENGINEERING_CONVENTION"
    replaces: str = ""
    pending: bool = False

    @property
    def modules(self):
        return self.scope.split()

    @property
    def before(self):
        return TASKS[self.start - 1]["before"]

    def extract(self, upstream):
        start, end = self.lines
        full = git(upstream, "show", check_oid(self.before) + ":" + self.path)
        raw = full.decode().splitlines()
        assert 1 <= start <= end <= len(raw)
        text = "\n".join(raw[start - 1 : end]).strip()
        # Keep the exact source span. The same heading and bytes are indexed
        # for raw documents and typed records. No synthetic answer is appended.
        symbol = f"L{start}-L{end}"
        title = f"{self.kind} · {self.path} · {symbol}"
        source = dict(
            repo="atlasrag",
            source_id="src",
            kind="code" if self.path.endswith(".py") else "design_document",
            code_commit=self.before,
            path=self.path,
            symbol=symbol,
            content_sha256=sha(full),
        )
        return title, text, source


def directory(key, stage, doc, a, b, scope, relates):
    return Span(key, stage, doc, (a, b), scope, relates, kind="DOMAIN_CONCEPT")


# start is the first task at which this item enters the project. Each change
# in the source is admitted at a real historical parent, never from HEAD.
SPANS = (
    Span("root", 1, T10, (14, 23), "runtime"),
    Span("transition", 1, T10, (54, 69), "runtime sync"),
    Span("ownership", 1, T10, (75, 80), "runtime launcher"),
    Span("pool", 1, T10, (82, 92), "runtime"),
    Span("cancel", 1, T10, (96, 101), "cache"),
    Span("barrier", 1, T10, (107, 110), "cache"),
    Span("parent", 1, T10, (112, 116), "parent cache"),
    Span("safety", 1, T10, (43, 43), "sync"),
    directory("modes", 1, T10, 32, 32, "", "transition"),
    directory("lock", 1, T10, 33, 33, "runtime launcher", "ownership"),
    directory("gate", 1, T10, 34, 35, "runtime sync", "transition"),
    directory("resources", 1, T10, 36, 37, "runtime", "root"),
    directory("freshness", 1, T10, 38, 38, "cache", "barrier"),
    directory("maintenance", 1, T10, 39, 40, "runtime sync", "transition"),
    directory("composition", 1, T10, 41, 42, "runtime", "root"),
    directory("canonical", 1, T10, 44, 45, "cache parent", "parent"),
    directory("write", 1, T10, 46, 46, "cache", "cancel"),
    Span("serving", 13, T11, (22, 23), "server"),
    Span("transport", 13, T11, (24, 24), "server query"),
    Span("sessions", 13, T11, (25, 25), "query"),
    Span("disconnect", 13, T11, (26, 26), "query stream"),
    Span("trace", 13, T11, (27, 27), "stream"),
    Span("progress", 13, T11, (28, 28), "stream"),
    Span("operations", 13, T11, (29, 29), "control"),
    Span("local", 13, T11, (30, 30), "launcher server"),
    Span("command", 13, T11, (31, 31), "cli"),
    Span("receipt-v1", 13, T11, (258, 258), "launcher"),
    directory("middleware", 13, T11, 194, 197, "server launcher", "local"),
    directory("session-owner", 13, T11, 198, 198, "query", "sessions"),
    directory("events", 13, T11, 199, 199, "stream", "trace"),
    directory("ledger", 13, T11, 200, 200, "control", "operations"),
    directory("supervision", 13, T11, 201, 202, "server query stream", "transport"),
    directory("launcher-owner", 13, T11, 203, 206, "launcher cli", "command"),
    Span(
        "cancel-before",
        18,
        "src/atlasrag/server/service.py",
        (75, 82),
        "query stream",
        "disconnect",
        kind="IMPLEMENTATION_FACT",
    ),
    Span(
        "cancel-after",
        19,
        "src/atlasrag/server/cancellation.py",
        (9, 16),
        "query stream",
        "disconnect",
        kind="IMPLEMENTATION_FACT",
    ),
    Span("receipt-v2", 21, T11, (264, 267), "launcher", replaces="receipt-v1"),
    Span("origin", 22, T12, (81, 84), "browser"),
    Span("display", 22, T12, (31, 34), "browser"),
    Span("poll", 22, T12, (428, 431), "browser"),
    Span("abort", 22, T12, (332, 334), "browser"),
    Span("hybrid", 22, T12, (27, 28), "index"),
    Span("accounting", 22, T12, (533, 533), "execution"),
    Span("package-draft", 22, T12, (117, 121), "browser", pending=True),
    directory("assets", 22, T12, 94, 97, "browser", "origin"),
)
BY_KEY = {f.key: f for f in SPANS}


def manifest(upstream):
    """Small public provenance file, with no copied source text."""
    facts = []
    for span in SPANS:
        title, body, src = span.extract(upstream)
        facts.append(
            dict(
                key=span.key,
                start=span.start,
                scope=span.modules,
                relation=span.relates,
                replaces=span.replaces,
                kind=span.kind,
                pending=span.pending,
                source=src,
                span_sha256=sha(body.encode()),
                heading=title,
            )
        )
    return facts


def check_sources(upstream):
    expected = json.loads((ROOT / "facts.json").read_text())
    if expected != manifest(upstream):
        raise ValueError("Source material does not match the frozen cohort")
