"""Local operator registration. MCP calls never accept repository roots."""

import json
import os
from collections.abc import Mapping
from pathlib import Path

from .code import snapshot, verify_repo
from .errors import CairnError, require
from .git import ancestor, commit
from .models import ProjectBinding, WorkspaceBinding, now
from .safety import atomic_write, canonical, checked_id, digest, private_dir, safe_path
from .store import Store, is_binding_path
from .views import MAIN, channel_records


def binding_name(workspace_id: str) -> str:
    return f"channels/workspaces/{checked_id(workspace_id)}/binding.json"


def marker(project_id: str) -> bytes:
    # A JSON object is also a YAML 1.2 document. Never load arbitrary YAML tags.
    return canonical({"project_id": project_id, "policy_version": 1}) + b"\n"


def mark_data_root(home: Path) -> None:
    path = safe_path(private_dir(home) / ".cairn-home")
    expected = canonical({"format": "cairn-home", "version": 1})
    try:
        atomic_write(path, expected, create=True)
    except FileExistsError:
        require(path.is_file() and path.read_bytes() == expected)


class Binding(ProjectBinding):
    @property
    def repo(self) -> Path:
        return safe_path(Path(self.repo_root))

    @property
    def store(self) -> Store:
        return Store(Path(self.home) / "projects" / self.project_id)

    @property
    def prefix(self) -> str:
        return f"channels/workspaces/{self.workspace_id}"

    def workspace(
        self, revision: str | None = None, *, check_code: bool = True
    ) -> WorkspaceBinding:
        rev = revision or self.store.head()
        return self._workspace_at(rev, self.store.read(rev), check_code=check_code)

    def _workspace_at(
        self, rev: str, files: Mapping[str, bytes], *, check_code: bool
    ) -> WorkspaceBinding:
        """Only accepts the immutable files just read by the owning service at rev."""
        root = self.repo
        verify_repo(root)
        public_file = safe_path(root / ".cairn" / "project.yaml")
        require(
            public_file.is_file() and public_file.read_bytes() == marker(self.project_id),
            "PROJECT_NOT_BOUND",
        )
        store = self.store
        require(json.loads(files["project.json"])["project_id"] == self.project_id)
        name = binding_name(self.workspace_id)
        require(name in files, "PROJECT_NOT_BOUND")
        ws = WorkspaceBinding.model_validate_json(files[name])
        require(ws.workspace_id == self.workspace_id and ws.root_digest == digest(str(root)))
        require(ws.state == "active", "REBASE_REQUIRED")
        ancestor(store.path, ws.base_memory_revision, rev)
        if check_code:
            ancestor(root, ws.base_code_commit, commit(root))
        return ws


def registration(config: Path) -> Binding:
    """Read trusted operator coordinates even when the original source is lost."""
    config = safe_path(config)
    require(config.is_file(), "PROJECT_NOT_BOUND")
    require(config.stat().st_uid == os.getuid() and config.stat().st_mode & 0o077 == 0)
    binding = Binding.model_validate_json(config.read_bytes())
    require(not config.is_relative_to(binding.repo))
    require(not safe_path(Path(binding.home)).is_relative_to(binding.repo))
    return binding


def load(config: Path) -> Binding:
    binding = registration(config)
    binding.workspace(check_code=False)
    return binding


def bind(
    config: Path,
    home: Path,
    repo: Path,
    project_id: str,
    workspace_id: str,
    actor: str = "local-client",
) -> Binding:
    config, home, root = map(safe_path, (config, home, repo))
    require(not config.exists() and not config.is_relative_to(root))
    require(not config.is_relative_to(home / "projects"))
    require(not root.is_relative_to(home) and not home.is_relative_to(root))
    initial = snapshot(root)
    checked_id(project_id)
    checked_id(workspace_id)
    result = Binding(
        project_id=project_id,
        workspace_id=workspace_id,
        actor=actor,
        home=str(home),
        repo_root=str(root),
    )
    public_file = safe_path(root / ".cairn" / "project.yaml")
    expected_marker = marker(project_id)
    if public_file.exists():
        require(public_file.is_file() and public_file.read_bytes() == expected_marker)
    mark_data_root(home)
    private_dir(home / "projects")
    private_dir(config.parent)
    store = result.store
    with store.lock():
        if store.uninitialized():
            store.publish(
                None,
                {
                    "project.json": canonical(
                        {
                            "project_id": project_id,
                            "created_at": now(),
                            "base_code_commit": initial.head_commit,
                        }
                    ),
                    "policy.json": canonical({"version": 1}),
                },
            )
        base = store.head()
        files = store.read(base)
        project = json.loads(files["project.json"])
        require(project["project_id"] == project_id)
        if "base_code_commit" in project:
            ancestor(root, project["base_code_commit"], initial.head_commit)
        else:
            # S1 stores predate the project-level anchor.
            anchors = [
                WorkspaceBinding.model_validate_json(value).base_code_commit
                for key, value in files.items()
                if is_binding_path(key)
            ]
            if anchors:
                ancestor(root, anchors[0], initial.head_commit)
        name = binding_name(workspace_id)
        if name in files:
            existing = WorkspaceBinding.model_validate_json(files[name])
            require(existing.root_digest == digest(str(root)))
            ancestor(root, existing.base_code_commit, commit(root))
        else:
            for anchor in {r.code_commit for r in channel_records(files, MAIN).values()}:
                ancestor(root, anchor, initial.head_commit)
            ws = WorkspaceBinding(
                workspace_id=workspace_id,
                base_code_commit=initial.head_commit,
                base_memory_revision=base,
                root_digest=digest(str(root)),
            )
            store.publish(base, {name: canonical(ws)})
        if not public_file.exists():
            atomic_write(public_file, expected_marker, create=True)
        try:
            atomic_write(config, canonical(result), create=True)
        except FileExistsError:
            raise CairnError("SCOPE_DENIED") from None
    return result
