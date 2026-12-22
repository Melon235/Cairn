"""Typed edges, lifecycle closure and bounded one-hop navigation."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Self

from pydantic import model_validator

from .errors import require
from .models import Edge, Id, MemoryRecord, Model, Relation
from .scopes import compatible

if TYPE_CHECKING:
    from .views import Records

MAX_CHAIN = 4096
NODE_LIMIT = 8
CONFLICT = "LIFECYCLE_CONFLICT"


class RelationFilter(Model):
    anchor_id: Id
    edge: Edge
    direction: Literal["incoming", "outgoing"]

    @model_validator(mode="after")
    def current_only(self) -> Self:
        if self.edge == "supersedes" and self.direction != "incoming":
            raise ValueError("only lookup of a current successor is supported")
        return self


@dataclass(frozen=True)
class Link:
    origin: str
    edge: Relation


def _endpoint(origin: MemoryRecord, target: MemoryRecord, edge: Relation) -> None:
    a, b = origin.applicability, target.applicability
    require(not (a.workspace_id and b.workspace_id and a.workspace_id != b.workspace_id))
    require(not (a.snapshot and b.snapshot and a.snapshot != b.snapshot))
    require(compatible(origin.scope, target.scope))
    refs = {s.source_id: s for s in origin.sources}
    ids = set(edge.source_ids)
    require(len(ids) == len(edge.source_ids) and ids <= refs.keys(), "SOURCE_UNVERIFIED")
    require({s.repo for s in (*origin.sources, *target.sources)} == {origin.sources[0].repo})
    if edge.type in {"implemented_by", "verified_by"}:
        require(target.kind == "IMPLEMENTATION_FACT", "INVALID_REQUEST")
        if edge.type == "verified_by":
            require(any(refs[i].kind == "test" for i in ids), "SOURCE_UNVERIFIED")
    elif edge.type == "justified_by":
        require(
            target.kind in {"ARCHITECTURE_DECISION", "BUSINESS_RULE", "ENGINEERING_CONVENTION"},
            "INVALID_REQUEST",
        )
    elif edge.type == "supersedes":
        require(target.kind == origin.kind, "INVALID_REQUEST")


def validate_relations(records: "Records", *, pending: bool = False) -> None:
    """Validate the whole view. Pending drafts cannot retire a target yet."""
    next_id: dict[str, str] = {}
    for mid, record in records.items():
        seen = set()
        previous = False
        for edge in record.relations:
            target = edge.target_id
            require(target in records and target != mid, "SOURCE_UNVERIFIED")
            key = (edge.type, target)
            require(key not in seen, "INVALID_REQUEST")
            seen.add(key)
            _endpoint(record, records[target], edge)
            if edge.type == "supersedes":
                require(not previous and target not in next_id, CONFLICT)
                previous = True
                next_id[target] = mid
    # Each replacement has only one predecessor. Count the full depth even
    # when we encounter a suffix that was already validated.
    depth: dict[str, int] = {}
    for mid, record in records.items():
        if not pending:
            require(record.lifecycle in {"accepted", "superseded", "deprecated"}, CONFLICT)
            require((record.lifecycle == "superseded") == (mid in next_id), CONFLICT)
        path: dict[str, None] = {}
        node = mid
        while node in next_id and node not in depth:
            require(node not in path and len(path) < MAX_CHAIN, CONFLICT)
            path[node] = None
            node = next_id[node]
        distance = depth.get(node, 0)
        require(distance + len(path) <= MAX_CHAIN, CONFLICT)
        for node in reversed(path):
            distance += 1
            depth[node] = distance


def neighbors(links: list[Link], selected: RelationFilter) -> tuple[set[str], int]:
    """Ordinary filters use one hop. Successor lookups walk the entire chain."""
    anchor = selected.anchor_id
    if selected.edge == "supersedes":
        successors = {
            link.edge.target_id: link.origin for link in links if link.edge.type == "supersedes"
        }
        hops = 0
        while anchor in successors:
            require(hops < MAX_CHAIN, CONFLICT)
            anchor = successors[anchor]
            hops += 1
        return ({anchor} if hops else set()), hops
    incoming = selected.direction == "incoming"
    return {
        link.origin if incoming else link.edge.target_id
        for link in links
        if link.edge.type == selected.edge
        and (link.edge.target_id if incoming else link.origin) == anchor
    }, 1


def expand(
    links: list[Link], matched: "Records", seeds: list[str]
) -> tuple[list[dict[str, Any]], int]:
    """One deterministic path per neighbor, without recursively seeding from hits."""
    priority = {mid: i for i, mid in enumerate(dict.fromkeys(seeds)) if mid in matched}
    paths: list[tuple[int, str, str, str, Link]] = []
    for link in links:
        a, b, kind = link.origin, link.edge.target_id, link.edge.type
        if kind == "supersedes" or a not in matched or b not in matched:
            continue
        if a in priority:
            paths.append((priority[a], b, kind, a, link))
        if b in priority:
            paths.append((priority[b], a, kind, b, link))
    seen = set()
    used_links = set()
    result: list[dict[str, Any]] = []
    for _, mid, _, anchor, link in sorted(paths, key=lambda row: row[:4] + (row[4].origin,)):
        # Both endpoints can be direct hits. Present the registered edge once.
        if mid in seen or link in used_links:
            continue
        used_links.add(link)
        seen.add(mid)
        if len(result) >= NODE_LIMIT:
            continue
        result.append(
            {
                "memory_id": mid,
                "record_version": matched[mid].record_version,
                "anchor_id": anchor,
                "anchor_version": matched[anchor].record_version,
                "origin": link.origin,
                "relation": link.edge.model_dump(mode="json"),
                "validation_state": "source_checked",
            }
        )
    return result, len(seen) - len(result)
