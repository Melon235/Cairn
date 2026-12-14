"""Local management CLI. Errors have the same safe shape as tool errors."""

import argparse
import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel, ValidationError

from . import __version__
from .binding import bind, load
from .code import snapshot
from .errors import CairnError
from .models import CodeSnapshot, Draft, MemoryRecord, ProjectBinding, WorkspaceBinding

SCHEMAS: list[type[BaseModel]] = [
    ProjectBinding,
    WorkspaceBinding,
    CodeSnapshot,
    Draft,
    MemoryRecord,
]


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="cairn")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument(
        "--config",
        type=Path,
        default=Path(
            os.environ.get("CAIRN_CONFIG", "~/.config/cairn/binding.json")
        ).expanduser(),
    )
    commands = root.add_subparsers(required=True, dest="command")
    project = commands.add_parser("project")
    register = project.add_subparsers(required=True, dest="action").add_parser("bind")
    register.add_argument("--project", required=True)
    register.add_argument("--workspace", required=True)
    register.add_argument("--repo", type=Path, default=Path.cwd())
    register.add_argument("--home", type=Path, default=Path.home() / ".local/share/cairn")
    commands.add_parser("schema")
    commands.add_parser("status")
    return root


def execute(args: argparse.Namespace) -> object:
    if args.command == "schema":
        return {m.__name__: m.model_json_schema() for m in SCHEMAS}
    if args.command == "project":
        bound = bind(args.config, args.home, args.repo, args.project, args.workspace)
    else:
        bound = load(args.config)
    ws = bound.workspace()
    return {
        "project_id": bound.project_id,
        "workspace": ws.model_dump(),
        "memory_revision": bound.store.head(),
        "code_snapshot": snapshot(bound.repo).model_dump(),
    }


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
        print(json.dumps(result, ensure_ascii=False))
        return 0
    print(json.dumps(error.public()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
