"""Bounded, turn-local hints for explaining a refresh. Never carry an observation forward."""

from typing import Literal

from pydantic import Field

from .claim_dependencies import MAX_FILES
from .claims import MAX_CLAIMS, ClaimCheckPlan, Private
from .models import Digest, Id
from .safety import digest


class PriorItem(Private):
    version: Digest
    definition: Digest | None
    anchors: Digest
    reads: tuple[Digest, ...] = Field(max_length=MAX_FILES)
    test: bool


class PriorView(Private):
    boundary: Digest
    code: Digest
    files: dict[Digest, Digest] = Field(max_length=MAX_FILES)
    items: dict[Id, PriorItem] = Field(max_length=MAX_CLAIMS)
    omissions: Digest


class Impact(Private):
    kind: Literal["FULL", "DIFF"]
    changed_files: int = Field(ge=0, le=MAX_FILES * 2)
    actions: dict[Id, Literal["REUSE", "REBIND", "RECHECK", "UNKNOWN", "REMOVED"]]
    fresh: tuple[Id, ...]


def summarize(plan: ClaimCheckPlan) -> PriorView:
    """Keep edges to all read inputs, including transitive ones beyond visible anchors."""
    files = {}
    items = {}
    for item in plan.claims:
        dep = item.dependency
        reads = set()
        if dep:
            for anchor in dep.anchors:
                name = digest(anchor.path)
                files[name] = anchor.file_sha256
                reads.add(name)
        items[item.key] = PriorItem(
            version=digest(
                [item.version, item.group, item.assessment.status, item.assessment.reason]
            ),
            definition=digest([dep.input_id, dep.facet, dep.digest])
            if dep and dep.resolved
            else None,
            anchors=digest([a.model_dump(mode="json") for a in dep.anchors] if dep else []),
            reads=tuple(sorted(reads)),
            test=bool(item.minimum_keys),
        )
    return PriorView(
        boundary=digest(plan.pin.model_dump(mode="json", exclude={"code_fingerprint"})),
        code=plan.pin.code_fingerprint,
        files=files,
        items=items,
        omissions=digest(plan.omissions),
    )


def difference(
    old: PriorView | None, current: PriorView, snapshot: str, plan: ClaimCheckPlan
) -> Impact:
    """Compare projections after the complete current plan has already been established.

    REUSE means the same static projection only. No prior value authorizes a probe or
    contributes to a decision. All runtime results still need the final pin.
    """
    fresh = tuple(i.key for i in plan.claims if i.group)
    if (
        old is None
        or old.code != snapshot
        or old.boundary != current.boundary
        or old.omissions != current.omissions
        or any(not set(item.reads) <= old.files.keys() for item in old.items.values())
    ):
        return Impact(
            kind="FULL",
            changed_files=0,
            actions={k: "RECHECK" for k in current.items},
            fresh=fresh,
        )
    changed = {
        f
        for f in old.files.keys() | current.files.keys()
        if old.files.get(f) != current.files.get(f)
    }
    affected = {
        key
        for side in (old, current)
        for key, item in side.items.items()
        if not changed.isdisjoint(item.reads)
    }
    actions: dict[Id, Literal["REUSE", "REBIND", "RECHECK", "UNKNOWN", "REMOVED"]] = {}
    for k in sorted(old.items.keys() | current.items.keys()):
        left = old.items.get(k)
        right = current.items.get(k)
        if right is None:
            actions[k] = "REMOVED"
        elif left is None or left.version != right.version:
            actions[k] = "RECHECK"
        elif right.test:
            actions[k] = "RECHECK" if old.code != current.code else "REUSE"
        elif not left.definition or not right.definition:
            actions[k] = "UNKNOWN"
        elif left.definition != right.definition:
            actions[k] = "RECHECK"
        elif k in affected or left.anchors != right.anchors:
            actions[k] = "REBIND"
        else:
            actions[k] = "REUSE"
    return Impact(
        kind="DIFF",
        changed_files=len(changed),
        actions=actions,
        fresh=fresh if old.code != current.code else (),
    )
