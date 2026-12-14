"""Local management CLI. Errors have the same safe shape as tool errors."""

import argparse
import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel, ValidationError

from . import __version__
from .archive_models import ArchiveManifest, ArchivePolicy, Verification
from .archives import Archives
from .binding import bind, load, registration
from .changes import ChangeReceipt, ChangeRequest, Proposal
from .code import snapshot, source_digest
from .context import ContextPack, ContextRequest, MemoryQuery, QueryService
from .errors import CairnError
from .evidence import sync
from .models import CodeSnapshot, Draft, MemoryRecord, ProjectBinding, WorkspaceBinding
from .service import MemoryService
from .wiki import Wiki

SCHEMAS: list[type[BaseModel]] = [
    ProjectBinding,
    WorkspaceBinding,
    CodeSnapshot,
    Draft,
    MemoryRecord,
    ChangeRequest,
    ChangeReceipt,
    Proposal,
    ContextPack,
    ContextRequest,
    MemoryQuery,
    ArchivePolicy,
    ArchiveManifest,
    Verification,
]


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="cairn",
        description="Versioned project memory for a trusted local Git workspace.",
    )
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument(
        "--config",
        type=Path,
        help="Private binding file. Defaults to CAIRN_CONFIG or ~/.config/cairn/binding.json.",
        default=Path(
            os.environ.get("CAIRN_CONFIG", "~/.config/cairn/binding.json")
        ).expanduser(),
    )
    commands = root.add_subparsers(required=True, dest="command")
    project = commands.add_parser("project", help="Register a Git workspace.")
    register = project.add_subparsers(required=True, dest="action").add_parser(
        "bind", help="Create a binding and the public project marker."
    )
    register.add_argument("--project", required=True)
    register.add_argument("--workspace", required=True)
    register.add_argument("--repo", type=Path, default=Path.cwd(), help="Git worktree root.")
    register.add_argument(
        "--home",
        type=Path,
        default=Path.home() / ".local/share/cairn",
        help="Private data root outside any business repository.",
    )
    commands.add_parser("schema", help="Print JSON Schemas without opening a project.")
    commands.add_parser("status", help="Inspect the binding, snapshot and watermarks.")
    serve_command = commands.add_parser("serve", help="Serve MCP tools over local stdio.")
    serve_command.add_argument("--transport", choices=["stdio"], default="stdio")
    for command, info in (
        ("context", "Read applicable constraints and evidence within a byte budget."),
        ("query", "Page through the structured record set."),
        ("capture", "Submit a change or a reasoned no-op."),
    ):
        commands.add_parser(command, help=info).add_argument(
            "request", help="JSON file, or - for stdin"
        )
    commands.add_parser("migrate", help="Apply PostgreSQL migrations.")
    commands.add_parser("repair", help="Rebuild the PostgreSQL projection from Git.")
    commands.add_parser(
        "index", help="Synchronize accepted records to local AtlasRAG."
    ).add_argument("action", choices=("sync",))
    commands.add_parser("wiki", help="Build derived navigation.").add_argument(
        "action", choices=("build",)
    )
    archive = commands.add_parser("archive", help="Manage full snapshots.").add_subparsers(
        dest="action", required=True
    )
    create = archive.add_parser("create", help="Pin, build, verify and publish a snapshot.")
    create.add_argument("--project", required=True)
    create.add_argument("--key")
    archive.add_parser("status", help="Inspect the schedule or one job.").add_argument(
        "archive_id", nargs="?"
    )
    for operation, info in (
        ("verify", "Read, check and restore privately for verification."),
        ("restore", "Restore to a new data root without switching the active binding."),
        ("retry", "Retry a registered job at its original cutoff."),
    ):
        sub = archive.add_parser(operation, help=info)
        sub.add_argument("archive_id")
        if operation == "restore":
            sub.add_argument(
                "--target", type=Path, required=True, help="New or empty data root."
            )
    tick = (
        commands.add_parser("maintenance", help="Process one pending or due archive.")
        .add_subparsers(required=True, dest="action")
        .add_parser("tick")
    )
    tick.add_argument("--due-only", action="store_true", required=True)
    source = commands.add_parser("source", help="Hash a tracked file at HEAD.")
    source.add_argument("path", help="Repository-relative path.")
    change = commands.add_parser("change-get", help="Recover a receipt by idempotency key.")
    change.add_argument("key")
    closure = commands.add_parser("closure", help="Match a durable receipt to this snapshot.")
    closure.add_argument("action", choices=["check"])
    closure.add_argument("--key", required=True)
    closure.add_argument("--change-id", required=True)
    proposal = commands.add_parser("proposal", help="Inspect or decide a proposal locally.")
    proposal.add_argument("action", choices=("show", "approve", "reject"))
    proposal.add_argument("proposal_id")
    proposal.add_argument("--digest")
    proposal.add_argument("--expected-revision")
    rebase = commands.add_parser("rebase", help="Review and advance the workspace baseline.")
    rebase.add_argument("--expected-revision", required=True)
    rebase.add_argument("--code-commit", required=True)
    return root


def execute(args: argparse.Namespace) -> object:
    if args.command == "schema":
        return {m.__name__: m.model_json_schema() for m in SCHEMAS}
    if args.command == "project":
        bound = bind(args.config, args.home, args.repo, args.project, args.workspace)
    elif args.command == "archive" and args.action in {"verify", "restore"}:
        bound = registration(args.config)
    else:
        bound = load(args.config)
    service = MemoryService(bound)
    if args.command == "migrate":
        service.db.migrate()
        return {"schema_version": 3}
    if args.command == "maintenance":
        return Archives(service).create(due_only=True)
    if args.command == "archive":
        archives = Archives(service)
        if args.action == "create":
            if args.project != bound.project_id:
                raise CairnError("SCOPE_DENIED")
            return archives.create(args.key)
        if args.action == "status":
            return archives.status(args.archive_id)
        if args.action == "verify":
            return archives.verify(args.archive_id)
        if args.action == "retry":
            return archives.run(args.archive_id)
        return archives.restore(args.archive_id, args.target)
    if args.command == "index":
        return sync(service)
    if args.command == "wiki":
        return Wiki(service).build()
    if args.command == "repair":
        return {"projected_memory_revision": service.repair()}
    if args.command == "source":
        head = snapshot(bound.repo).head_commit
        return {
            "repo": bound.project_id,
            "code_commit": head,
            "path": args.path,
            "content_sha256": source_digest(bound.repo, head, args.path),
        }
    if args.command == "serve":
        import asyncio

        from .server import serve

        asyncio.run(serve(service))
        return None
    if args.command in {"capture", "context", "query"}:
        data = (
            sys.stdin.buffer.read() if args.request == "-" else Path(args.request).read_bytes()
        )
        if args.command == "context":
            return (
                QueryService(service)
                .context(ContextRequest.model_validate_json(data))
                .model_dump()
            )
        if args.command == "query":
            return QueryService(service).query(MemoryQuery.model_validate_json(data))
        return service.capture(ChangeRequest.model_validate_json(data)).model_dump()
    if args.command == "change-get":
        return service.change_get(args.key).model_dump()
    if args.command == "closure":
        return service.check_closure(args.key, args.change_id)
    if args.command == "proposal":
        if args.action == "show":
            prop = service.proposal(args.proposal_id)
            return {"proposal_digest": prop.proposal_digest, "proposal": prop.model_dump()}
        if not args.digest or not args.expected_revision:
            raise CairnError("INVALID_REQUEST")
        return service.review(
            args.proposal_id,
            args.digest,
            args.expected_revision,
            approve=args.action == "approve",
        )
    if args.command == "rebase":
        return service.rebase(args.expected_revision, args.code_commit)
    return service.status()


def main() -> int:
    args = parser().parse_args()
    try:
        result = execute(args)
    except CairnError as exc:
        error = exc
    except (ValidationError, ValueError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        if result is not None:
            print(json.dumps(result, ensure_ascii=False))
        return 0
    print(json.dumps(error.public()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
