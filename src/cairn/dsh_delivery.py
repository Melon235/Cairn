"""Bounded recovery for verified navigation facts, plus host-only parent decisions."""

import re
from collections import Counter
from pathlib import Path
from typing import Any

from .dsh_exports import MAX_LOCATOR_BYTES, locators, parse_source
from .errors import CairnError
from .models import MemoryRecord
from .safety import MAX_FILE, relative, safe_path, sha

_REVISION = re.compile(r"^([a-f0-9]{40}) ", re.MULTILINE)
MAX_EXTRA = 2  # the two slots between normal evidence and the existing detail-enabled cap


def revisions(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_REVISION.findall(text)))


def narrow_changes(records: list[MemoryRecord], history: set[str]) -> set[str]:
    """One broad commit alone does not justify adding every file as another lead."""
    counts = Counter(
        rev for r in records if r.memory_id in history for rev in revisions(r.body)
    )
    return {rev for rev, count in counts.items() if 2 <= count <= 6}


def common_change(
    text: str, seen: dict[str, str], narrow: set[str], *, require_all: bool
) -> tuple[str, str] | None:
    """Only reference an actually admitted revision. Compare all 40 digits."""
    changes = revisions(text)
    shared = [rev for rev in changes if rev in seen]
    if not shared or (require_all and len(shared) != len(changes)):
        return None
    if len(shared) < 2 and not narrow.intersection(shared):
        return None
    rev = next((value for value in shared if value in narrow), shared[0])
    return seen[rev], rev


class LocatorVerifier:
    """One bounded task, with optional digest-checked reuse of large static symbol tables."""

    def __init__(
        self, root: Path, cache: dict[tuple[str, str, str], tuple[str, ...]] | None = None
    ):
        self.root = root
        self.cache = cache
        self.remaining = 12 * 1024 * 1024

    def read(self, path: str, checksum: str, body: str) -> tuple[str, ...]:
        # The cache holds only previously published locators, never a source
        # blob. Check the actual current bytes even on a cache hit.
        try:
            file = safe_path(self.root / relative(path))
            limit = min(self.remaining, MAX_FILE)
            if not file.is_file() or file.stat().st_size > limit:
                return ()
            with file.open("rb") as handle:
                data = handle.read(limit + 1)
        except (CairnError, OSError, ValueError):
            return ()
        self.remaining -= len(data)
        if len(data) > limit or sha(data) != checksum:
            return ()
        key = path, checksum, sha(body.encode())
        if self.cache is not None and key in self.cache:
            return self.cache[key]
        tree = parse_source(data)
        if not tree:
            return ()
        published = set(body.splitlines())
        choices = tuple(
            line
            for line in locators(tree, path)
            if line in published and len(line.encode()) <= MAX_LOCATOR_BYTES
        )
        if self.cache is not None and len(data) > 256 * 1024:
            if len(self.cache) >= 16:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = choices
        return choices


def verified_locator(
    root: Path, record: dict[str, Any], excerpt: str, verifier: LocatorVerifier | None = None
) -> str | None:
    """Re-read only an eligible source. Never guess a new line."""
    path = record["title"]
    source = record["sources"][0]
    if source["path"] != path or source["kind"] != "code" or not path.endswith(".py"):
        return None
    choices = (verifier or LocatorVerifier(root)).read(
        path, source["content_sha256"], record["body"]
    )
    if not choices:
        return None
    # Prefer the matched symbol. For a shared change give a module entry, not a
    # claim that the named function itself was changed.
    for loc in excerpt.partition("\n")[0].split(", "):
        if loc in choices:
            return loc
    return next((loc for loc in choices if "." not in loc), choices[0])


def parent_flow(documents: tuple[dict[str, Any], ...]) -> list[dict[str, Any]]:
    """Each row corresponds to one parent rank, not one search candidate."""
    rows = []
    for doc in documents:
        score = doc["scores"].get("rerank_score")
        signal = "UNSCORED" if score is None else "POSITIVE" if score > 0.5 else "NONPOSITIVE"
        rows.append(dict(signal=signal, lexical=False, state="NOT_ELIGIBLE"))
    return rows
