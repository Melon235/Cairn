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
from .checks import CheckDecision, CheckPlanningRequest, plan_checks
from .code import snapshot, source_digest
from .context import ContextPack, ContextRequest, MemoryQuery, QueryService
from .dsh_detail import DetailRequest, TraceLookup, identify, read_detail
from .dsh_faults import FaultReview, discover, prepare
from .dsh_recall import Recall
from .errors import CairnError
from .evidence import sync
from .handoff import HandoffPlan, HandoffRequest, plan_handoff
from .models import CodeSnapshot, Draft, MemoryRecord, ProjectBinding, WorkspaceBinding
from .pages import WikiGet, WikiPage
from .safety import MAX_FILE, scan
from .service import MemoryService
from .wiki import Wiki

SCHEMAS: list[type[BaseModel]] = [
    ProjectBinding,
    WorkspaceBinding,
    FaultReview,
    DetailRequest,
    TraceLookup,
    Recall,
    CodeSnapshot,
    Draft,
    MemoryRecord,
    ChangeRequest,
    ChangeReceipt,
    CheckPlanningRequest,
    CheckDecision,
    HandoffRequest,
    HandoffPlan,
    Proposal,
    ContextPack,
    ContextRequest,
    MemoryQuery,
    WikiGet,
    WikiPage,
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
        ("dsh-lesson", "Prepare a sourced fault review for explicit capture, without writing."),
        ("plan-checks", "Compare local test observations with the current checkout."),
        ("plan-handoff", "Locate entry points and check the minimum delivery regressions."),
    ):
        commands.add_parser(command, help=info).add_argument(
            "request", help="JSON file, or - for stdin"
        )
    for command, info in (
        ("dsh-index", "Import first-parent Python history as versioned workspace facts."),
        ("dsh-faults", "List historical fault candidates for review, without writing."),
    ):
        history = commands.add_parser(command, help=info)
        history.add_argument("--source-root", required=True, help="Tracked source directory.")
        history.add_argument("--tests-root", default="tests")
        history.add_argument("--commits", type=int, default=1800)
        if command == "dsh-index":
            history.add_argument(
                "--package-tests",
                action="store_true",
                help="Treat conventional tests inside the source package as test associations.",
            )
    commands.add_parser(
        "dsh-read", help="Read an exact memory or published Wiki section from stdin."
    )
    build = commands.add_parser(
        "dsh-release", help="Check approved modules and a packaged Python JSON-lines app."
    )
    build.add_argument("--policy", required=True, type=Path)
    build.add_argument("--policy-sha256", required=True)
    build.add_argument("--validate-only", action="store_true")
    assess = commands.add_parser("dsh-assess", help="Private dsh verification protocol.")
    assess.add_argument("--host-json", required=True, action="store_true")
    mode = assess.add_mutually_exclusive_group()
    mode.add_argument("--validate-policy", action="store_true")
    mode.add_argument("--turn-worker", action="store_true")
    commands.add_parser(
        "dsh-identify",
        help="Resolve private trace identities against this project's active versions.",
    )
    reader = commands.add_parser(
        "dsh-recall", help="Read a bounded dsh task from stdin in the bound repository."
    )
    ranking = reader.add_mutually_exclusive_group()
    ranking.add_argument(
        "--atlas-local",
        action="store_true",
        help="Try local AtlasRAG and report degradation (legacy option).",
    )
    ranking.add_argument(
        "--retrieval",
        choices=("auto", "vector", "atlas-required", "lexical"),
        default="lexical",
        help="Local lexical recall by default. Older evaluation modes require explicit selection.",
    )
    reader.add_argument(
        "--host-json",
        action="store_true",
        help="Return the versioned dsh host envelope including local retrieval counters.",
    )
    host = commands.add_parser(
        "dsh-reader", help="Serve one bound checkout on a private, foreground Unix socket."
    )
    host.add_argument(
        "--socket", required=True, type=Path, help="Fresh path in a private directory."
    )
    host.add_argument(
        "--retrieval",
        choices=("auto", "vector", "atlas-required", "lexical"),
        default="lexical",
    )
    host.add_argument(
        "--idle-seconds", type=int, default=900, help="Stop after 1..86400 idle seconds."
    )
    weights = host.add_mutually_exclusive_group()
    weights.add_argument(
        "--gpu-idle-seconds",
        type=int,
        default=0,
        help="Hold the dedicated local GPU lease across reads for 1..60 idle seconds (0 off).",
    )
    weights.add_argument(
        "--keep-models",
        action="store_true",
        help="Park local weights in RAM between GPU leases.",
    )
    commands.add_parser("migrate", help="Apply PostgreSQL migrations.")
    commands.add_parser("repair", help="Rebuild the PostgreSQL projection from Git.")
    index = commands.add_parser(
        "index",
        help="Synchronize eligible records and published Wiki sections to local AtlasRAG.",
    )
    index.add_argument("action", choices=("sync",))
    index.add_argument("--full", action="store_true", help="Rebuild every eligible document.")
    wiki = commands.add_parser(
        "wiki", help="Read versioned pages or build derived navigation."
    ).add_subparsers(dest="action", required=True)
    wiki.add_parser("build", help="Build derived navigation.")
    get = wiki.add_parser("get", help="Read a Wiki page or one of its sections.")
    get.add_argument("page_id")
    get.add_argument("--section-id")
    get.add_argument("--page-version", help="Require this exact page version.")
    get.add_argument(
        "--view",
        choices=("published", "latest"),
        default="published",
        help="Use latest for editing, including pending or stale content.",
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
    if args.command == "dsh-assess":
        from .claims import MAX_IPC
        from .dsh_assess import dispatch as assess
        from .dsh_assess import load_policy, serve_turn

        policy = Path(os.environ["CAIRN_VERIFICATION_POLICY"])
        if args.validate_policy:
            _, identity = load_policy(policy, Path.cwd())
            return {"schema": 1, "policy_digest": identity}
        if args.turn_worker:
            serve_turn(args.config, policy, sys.stdin.buffer, sys.stdout.buffer)
            return None
        raw = sys.stdin.buffer.read(MAX_IPC + 1)
        result = assess(MemoryService(load(args.config)), Path.cwd(), policy, raw)
        sys.stdout.buffer.write(result)
        return None
    if args.command == "project":
        bound = bind(args.config, args.home, args.repo, args.project, args.workspace)
    elif args.command == "archive" and args.action in {"verify", "restore"}:
        bound = registration(args.config)
    else:
        bound = load(args.config)
    if args.command == "dsh-release":
        from .dsh_release import release

        return release(bound, args.policy, args.policy_sha256, validate_only=args.validate_only)
    if args.command in {"plan-checks", "plan-handoff", "dsh-lesson"}:
        if args.request == "-":
            raw = sys.stdin.buffer.read(MAX_FILE + 1)
        else:
            with Path(args.request).open("rb") as f:
                raw = f.read(MAX_FILE + 1)
        scan(raw)
        if args.command == "dsh-lesson":
            return prepare(
                MemoryService(bound), FaultReview.model_validate_json(raw)
            ).model_dump(mode="json")
        if args.command == "plan-handoff":
            return plan_handoff(bound, HandoffRequest.model_validate_json(raw)).model_dump(
                mode="json"
            )
        plan = plan_checks(bound, CheckPlanningRequest.model_validate_json(raw))
        return {"decisions": [d.model_dump(mode="json") for d in plan]}
    service = MemoryService(bound)
    if args.command == "dsh-reader":
        from .dsh_reader import serve as serve_reader

        serve_reader(
            service,
            args.config,
            args.socket,
            args.retrieval,
            args.idle_seconds,
            args.keep_models,
            args.gpu_idle_seconds,
        )
        return None
    if args.command == "dsh-faults":
        return discover(
            bound.repo,
            snapshot(bound.repo).head_commit,
            args.source_root,
            args.tests_root,
            args.commits,
        )
    if args.command == "dsh-index":
        from .dsh_history import publish

        return publish(
            service,
            args.source_root,
            args.tests_root,
            args.commits,
            package_tests=args.package_tests,
        )
    if args.command in {"dsh-recall", "dsh-read", "dsh-identify"}:
        from .dsh_recall import recall

        raw = sys.stdin.buffer.read(MAX_FILE + 1)
        scan(raw)
        if args.command == "dsh-identify":
            return identify(service, TraceLookup.model_validate_json(raw), Path.cwd())
        if args.command == "dsh-read":
            return read_detail(service, DetailRequest.model_validate_json(raw), Path.cwd())
        return recall(
            service,
            Recall.model_validate_json(raw),
            Path.cwd(),
            atlas_local=args.atlas_local,
            retrieval=None if args.atlas_local else args.retrieval,
            host_json=args.host_json,
        )
    if args.command == "migrate":
        service.db.migrate()
        return {"schema_version": 4}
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
        return sync(service, full=args.full)
    if args.command == "wiki":
        if args.action == "build":
            return Wiki(service).build()
        return service.wiki_get(
            WikiGet(
                page_id=args.page_id,
                section_id=args.section_id,
                page_version=args.page_version,
                view=args.view,
            )
        )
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
        if (
            args.command == "dsh-release"
            and not args.validate_only
            and (not isinstance(result, dict) or result.get("disposition") != "PASSED")
        ):
            return 2
        return 0
    print(json.dumps(error.public()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
