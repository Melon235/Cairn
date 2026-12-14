"""Resolve a whole Git snapshot before computing the active record set."""

from dataclasses import dataclass

from .changes import Proposal, ReceiptCore
from .errors import require
from .models import CodeSnapshot, MemoryRecord, WorkspaceBinding
from .safety import digest
from .store import Store

Files = dict[str, bytes]
Records = dict[str, MemoryRecord]
MAIN = "channels/main"


def prefix(workspace: str) -> str:
    return f"channels/workspaces/{workspace}"


def record_path(channel: str, memory_id: str) -> str:
    return f"{channel}/records/{memory_id}.md"


def channel_records(files: Files, channel: str) -> Records:
    records: Records = {}
    for name, data in files.items():
        if name.startswith(f"{channel}/records/"):
            r = MemoryRecord.parse(data)
            require(record_path(channel, r.memory_id) == name, "MEMORY_NOT_READY")
            expected_workspace = None if channel == MAIN else channel.split("/")[-1]
            require(r.applicability.workspace_id == expected_workspace, "MEMORY_NOT_READY")
            records[r.memory_id] = r
    return records


def active(records: Records, code: CodeSnapshot | None = None) -> Records:
    return {
        i: r
        for i, r in records.items()
        if r.lifecycle == "accepted"
        and (code is None or r.applicability.snapshot in {None, code.fingerprint})
    }


def fingerprint(records: Records) -> str:
    return digest({i: r.record_version for i, r in records.items()})


def validate_relations(records: Records) -> None:
    """All endpoints must be in this view. Supersession never crosses kinds or cycles."""
    edges: dict[str, set[str]] = {}
    for mid, record in records.items():
        seen = set()
        for rel in record.relations:
            require(rel.target_id in records and rel.target_id != mid, "SOURCE_UNVERIFIED")
            edge = (rel.type, rel.target_id)
            require(edge not in seen, "INVALID_REQUEST")
            seen.add(edge)
            if rel.type == "supersedes":
                require(records[rel.target_id].kind == record.kind, "INVALID_REQUEST")
                edges.setdefault(mid, set()).add(rel.target_id)
    # Iterative traversal avoids recursive blowups even with long histories.
    done: set[str] = set()
    for root in edges:
        stack = [(root, False)]
        visiting: set[str] = set()
        while stack:
            node, closing = stack.pop()
            if closing:
                visiting.remove(node)
                done.add(node)
            elif node not in done:
                require(node not in visiting, "INVALID_REQUEST")
                visiting.add(node)
                stack.append((node, True))
                stack.extend((target, False) for target in edges.get(node, set()))


@dataclass(frozen=True)
class View:
    records: Records
    proposals: dict[str, Proposal]
    base: WorkspaceBinding
    stale_main: bool

    def applicable(self, code: CodeSnapshot) -> Records:
        require(not self.stale_main, "REBASE_REQUIRED")
        return active(self.records, code)


def materialize(
    store: Store, files: Files, ws: WorkspaceBinding, *, base_files: Files | None = None
) -> View:
    base = base_files if base_files is not None else store.read(ws.base_memory_revision)
    main = channel_records(base, MAIN)
    stale = fingerprint(main) != fingerprint(channel_records(files, MAIN))
    channel = prefix(ws.workspace_id)
    all_records = {**main, **channel_records(files, channel)}
    for name in files:
        if name.startswith(f"{channel}/tombstones/"):
            mid = name.rsplit("/", 1)[1][:-5]
            require(
                mid in all_records
                and all_records[mid].lifecycle in {"superseded", "deprecated"},
                "MEMORY_NOT_READY",
            )
    validate_relations(all_records)
    proposals = {
        p.proposal_id: p
        for p in list_proposals(files)
        if p.workspace_id == ws.workspace_id and p.state == "pending"
    }
    return View(all_records, proposals, ws, stale)


def list_proposals(files: Files) -> list[Proposal]:
    return [
        Proposal.model_validate_json(data)
        for name, data in files.items()
        if name.startswith("proposals/")
    ]


def receipts(files: Files) -> list[ReceiptCore]:
    return [
        ReceiptCore.model_validate_json(data)
        for name, data in files.items()
        if name.startswith("receipts/")
    ]


def all_views(store: Store, files: Files) -> dict[str, Records]:
    result = {"main": channel_records(files, MAIN)}
    validate_relations(result["main"])
    bases: dict[str, Files] = {}
    for name, data in files.items():
        if name.endswith("/binding.json"):
            ws = WorkspaceBinding.model_validate_json(data)
            if ws.base_memory_revision not in bases:
                bases[ws.base_memory_revision] = store.read(ws.base_memory_revision)
            view = materialize(store, files, ws, base_files=bases[ws.base_memory_revision])
            result[f"ws/{ws.workspace_id}"] = view.records
    return result
