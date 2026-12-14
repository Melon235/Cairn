from cairn.changes import ChangeRequest
from cairn.code import source_digest
from cairn.git import commit


def request(service, key="c1", **data):
    status = service.status()
    return ChangeRequest.model_validate(
        dict(
            project_id="shop",
            workspace_id=service.bound.workspace_id,
            expected_memory_revision=status["committed_memory_revision"],
            code_snapshot=status["code_snapshot"],
            change_id=key,
            idempotency_key=key,
            summary="Implement retry",
            **data,
        )
    )


def draft(service, kind="BUSINESS_RULE", title="Retry", **extra):
    repo = service.bound.repo
    head = commit(repo)
    return {
        "kind": kind,
        "title": title,
        "body": "Keep the batch ID on retry.",
        "sources": [
            {
                "repo": service.bound.project_id,
                "source_id": "src",
                "kind": "design_document",
                "path": "design.md",
                "content_sha256": source_digest(repo, head, "design.md"),
                "code_commit": head,
            }
        ],
        **extra,
    }


def create(service, key="c1", kind="BUSINESS_RULE", publish_to="workspace", **extra):
    return request(
        service,
        key,
        operations=[
            {"op": "create", "record": draft(service, kind, **extra), "publish_to": publish_to}
        ],
    )


def approve(service, receipt):
    prop = service.proposal(receipt.proposal_ids[0])
    return service.review(
        prop.proposal_id, prop.proposal_digest, service.store.head(), approve=True
    )["memory_id"]


def modify(service, old, key, op="revise", publish_to="workspace", **extra):
    data = {
        "op": op,
        "target_id": old.memory_id,
        "expected_record_version": old.record_version,
        "publish_to": publish_to,
    }
    if op != "deprecate_proposal":
        data["record"] = draft(service, old.kind, **extra)
    return request(service, key, operations=[data])
