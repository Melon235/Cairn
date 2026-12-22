"""Derive and prove full archive coverage using an isolated bare store and SQL."""

import json
from pathlib import Path

from . import __version__
from .archive_files import checksum_file, container_digest, inventory
from .archive_models import ArchiveManifest, Pin, Verification
from .atlas import ATLAS_COMMIT
from .binding import Binding, binding_name
from .changes import proposal_path
from .db import Connection, Database
from .errors import require
from .git import ancestor
from .history import BAD, History, create_bundle, inspect_bundle, unpack
from .models import MANDATORY, MemoryRecord, Source, WorkspaceBinding
from .pages import parse_page
from .safety import canonical, digest, scan
from .store import Store, check_name, is_binding_path, is_wiki_path
from .views import Files, Records, all_views, fingerprint, list_proposals, receipts


def _description(
    pin: Pin, files: Files, history: History
) -> tuple[tuple[WorkspaceBinding, ...], tuple[str, ...], tuple[Source, ...]]:
    """Enumerate every workspace and original reference without reading external code."""
    project = json.loads(files["project.json"])
    require(
        project["project_id"] == pin.project_id
        and files["policy.json"] == canonical({"version": 1}),
        BAD,
    )
    bindings = {}
    commits = set(history.commits)
    if "base_code_commit" in project:
        commits.add(project["base_code_commit"])
    sources = dict(history.refs)
    for name, data in files.items():
        check_name(name)
        scan(data)
        if is_binding_path(name):
            ws = WorkspaceBinding.model_validate_json(data)
            require(name == binding_name(ws.workspace_id), BAD)
            bindings[ws.workspace_id] = ws
            commits.add(ws.base_code_commit)
    require(bindings, BAD)

    def collect(refs: tuple[Source, ...]) -> None:
        for ref in refs:
            require(ref.repo == pin.project_id, BAD)
            commits.add(ref.code_commit)
            sources[digest(ref)] = ref

    for name, data in files.items():
        if name.startswith("channels/workspaces/"):
            require(name.split("/")[2] in bindings, BAD)
        if name.endswith(".md"):
            record = MemoryRecord.parse(data)
            collect(record.sources)
            commits.add(record.code_commit)
    recs = receipts(files)
    require(len(recs) == pin.closure_count, BAD)
    for receipt in recs:
        require(receipt.project_id == pin.project_id and receipt.workspace_id in bindings, BAD)
        require(files[f"receipts/{receipt.key_digest}.json"] == canonical(receipt), BAD)
        commits.add(receipt.code_snapshot.head_commit)
        collect(receipt.test_evidence)
    for prop in list_proposals(files):
        require(prop.project_id == pin.project_id and prop.workspace_id in bindings, BAD)
        require(files[proposal_path(prop.proposal_id)] == canonical(prop), BAD)
        if prop.state != "pending":
            audit = json.loads(files[f"evidence/{prop.proposal_id}.json"])
            require(
                audit["decision"] == prop.state
                and audit["channel"] == prop.publish_to
                and audit["proposal_digest"]
                == digest(prop.model_copy(update={"state": "pending"})),
                BAD,
            )
        commits.update([prop.code_snapshot.head_commit, prop.record.code_commit])
        collect(prop.record.sources)
    return (
        tuple(bindings[k] for k in sorted(bindings)),
        tuple(sorted(commits)),
        tuple(sources[k] for k in sorted(sources)),
    )


def _payload(
    pin: Pin,
    files: Files,
    bundle: bytes,
    objects: History,
    *,
    software: dict[str, str] | None = None,
) -> Files:
    workspaces, commits, refs = _description(pin, files, objects)
    payload = {f"snapshot/{name}": data for name, data in files.items()}
    payload["source.bundle"] = bundle
    payload["evidence/sources.json"] = canonical([s.model_dump(mode="json") for s in refs])
    # Keep the original manifest byte-for-byte verifiable for pre-Wiki cutoffs.
    has_pages = any(is_wiki_path(name) for name in files)
    manifest = ArchiveManifest(
        **pin.model_dump(),
        archive_id=pin.identifier,
        workspaces=workspaces,
        channels=("main", *(f"ws/{ws.workspace_id}" for ws in workspaces)),
        code_commits=commits,
        external_references=refs,
        objects=inventory(payload),
        git_objects=objects.objects,
        policy_fingerprint=digest(pin.policy),
        software_versions={
            "cairn": __version__ if software is None else software["cairn"],
            "atlasrag_supported_commit": ATLAS_COMMIT
            if software is None
            else software["atlasrag_supported_commit"],
            "archive_format": "1",
            "source_schema": "2" if has_pages else "1",
        },
        coverage={
            "canonical_records": "full",
            "relations": "full",
            "proposals": "full",
            "receipts": "full",
            "history": "all ancestors",
            "wiki": "full, versioned pages" if has_pages else "omitted, derived",
            **({"generated_navigation": "omitted, derived"} if has_pages else {}),
            "search_index": "omitted, rebuild required",
            "external_repositories": "excluded",
        },
        restore_limitations=(
            "Only stored excerpts and reference metadata are included. Original code and external documents must remain available for revalidation.",
            "Rebind a compatible repository before serving. Rebuild the semantic index separately.",
            "Credentials, control database, operator configuration and earlier archive packages are excluded.",
        ),
    )
    payload["manifest.json"] = canonical(manifest)
    return payload


def build(store: Store, pin: Pin) -> Files:
    files = store.read(pin.cutoff_memory_revision)
    bundle = create_bundle(store, pin.cutoff_memory_revision)
    objects = inspect_bundle(bundle, pin.cutoff_memory_revision, pin.project_id)
    return _payload(pin, files, bundle, objects)


def _sets(records: Records) -> dict[str, list[str]]:
    accepted = [r for r in records.values() if r.lifecycle == "accepted"]
    return {
        "accepted": sorted(r.memory_id for r in accepted),
        "mandatory": sorted(r.memory_id for r in accepted if r.kind in MANDATORY),
        "exact": sorted(r.memory_id for r in accepted if r.applicability.snapshot is not None),
    }


def _project(
    db: Database, conn: Connection, store: Store, files: Files, manifest: ArchiveManifest
) -> Verification:
    revision = manifest.cutoff_memory_revision
    for ws in manifest.workspaces:
        ancestor(store.path, ws.base_memory_revision, revision)
    for prop in list_proposals(files):
        ancestor(store.path, prop.base_revision, revision)
    views = all_views(store, files)
    require(set(views) == set(manifest.channels), BAD)
    db.project(conn, revision, files, force=True, source_store=store)
    sid = db.store_id
    records = {}
    golden = {}
    for channel, items in sorted(views.items()):
        require(db.records(conn, channel, revision) == items, BAD)
        records[channel] = fingerprint(items)
        # SQL membership and source-side sets are computed separately. Never
        # assert that a historical exact-snapshot fact applies to today's code.
        actual: dict[str, list[str]] = {"accepted": [], "mandatory": [], "exact": []}
        for mid, kind, exact in conn.execute(
            "SELECT memory_id,record->>'kind',record->'applicability'->>'snapshot' "
            "FROM cairn_v1.records WHERE store_id=%s AND channel=%s "
            "AND record->>'lifecycle'='accepted'",
            (sid, channel),
        ):
            actual["accepted"].append(str(mid))
            if kind in MANDATORY:
                actual["mandatory"].append(str(mid))
            if exact is not None:
                actual["exact"].append(str(mid))
        actual = {k: sorted(v) for k, v in actual.items()}
        require(actual == _sets(items), BAD)
        golden[channel] = digest(actual)
    edges = sorted(
        (channel, mid, e.type, e.target_id, list(e.source_ids))
        for channel, items in views.items()
        for mid, r in items.items()
        for e in r.relations
    )
    actual_edges = list(
        conn.execute(
            "SELECT channel,source_id,edge_type,target_id,source_refs "
            "FROM cairn_v1.edges WHERE store_id=%s",
            (sid,),
        )
    )
    require(sorted(actual_edges, key=canonical) == sorted(edges, key=canonical), BAD)
    recs = {r.key_digest: r.model_dump(mode="json") for r in receipts(files)}
    actual_recs = {
        str(key): value
        for key, value in conn.execute(
            "SELECT key_digest,receipt FROM cairn_v1.receipts WHERE store_id=%s", (sid,)
        )
    }
    require(actual_recs == recs and len(recs) == manifest.closure_count, BAD)
    pages = {}
    for name, data in files.items():
        if is_wiki_path(name):
            head = parse_page(name, data, manifest.project_id).latest
            pages[head.workspace_id, head.page_id] = (head.page_version, data)
    projected_pages = {
        (workspace, page_id): (version, canonical(raw))
        for workspace, page_id, version, raw in conn.execute(
            "SELECT workspace_id,page_id,latest_page_version,page_state "
            "FROM cairn_v1.wiki_pages WHERE store_id=%s",
            (sid,),
        )
    }
    require(projected_pages == pages, BAD)
    return Verification(
        archive_id=manifest.archive_id,
        cutoff_memory_revision=revision,
        snapshot_sha256=container_digest(files),
        git_objects=len(manifest.git_objects),
        files=len(files),
        workspaces=len(manifest.workspaces),
        receipts=len(recs),
        proposals=len(list_proposals(files)),
        source_references=len(manifest.external_references),
        relations=len(edges),
        record_sets=records,
        golden_queries=golden,
        edges_sha256=digest(edges),
        receipts_sha256=digest(recs),
        wiki_pages=len(pages) or None,
    )


def verify_in(
    data: Files,
    pin: Pin,
    bound: Binding,
    conn: Connection,
    home: Path,
    *,
    target_db: Database | None = None,
    expected_digest: str | None = None,
) -> Verification:
    """Independently restore the sealed bytes. With no target, SQL is rolled back."""
    payload = dict(data)
    if expected_digest is not None:
        require(container_digest(payload) == expected_digest, BAD)
        checksums = payload.pop("checksums.sha256")
        require(checksums == checksum_file(payload), BAD)
        report = payload.pop("verification.json")
    else:
        report = None
    manifest = ArchiveManifest.model_validate_json(payload["manifest.json"])
    require(pin.project_id == bound.project_id and manifest.archive_id == pin.identifier, BAD)
    bundle = payload["source.bundle"]
    inventory_hashes = inspect_bundle(bundle, pin.cutoff_memory_revision, pin.project_id)
    require(inventory_hashes.objects == manifest.git_objects, BAD)
    scratch = bound.model_copy(update={"home": str(home)})
    store = scratch.store
    unpack(store, bundle, pin.cutoff_memory_revision, inventory_hashes)
    files = store.read(pin.cutoff_memory_revision)
    # Deliberately reconstruct the full payload from the Git tip. Reject
    # missing files, extras, mismatched bindings and changed manifest claims.
    # Producer version labels come from the signed-off manifest. The reader
    # enforces the format and source versions independently of its own build.
    require(
        _payload(pin, files, bundle, inventory_hashes, software=manifest.software_versions)
        == payload,
        BAD,
    )
    db = target_db or Database(scratch)
    with conn.transaction(force_rollback=target_db is None):
        require(db.watermark(conn) is None, "SCOPE_DENIED")
        result = _project(db, conn, store, files, manifest)
        if report is not None:
            require(canonical(result) == report, BAD)
    return result
