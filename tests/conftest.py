import subprocess
from pathlib import Path

import pytest


def vcs(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "code"
    root.mkdir()
    vcs(root, "init", "-q", "-b", "main")
    vcs(root, "config", "user.name", "Cairn Test")
    vcs(root, "config", "user.email", "test@example.invalid")
    (root / "design.md").write_text("Retry must retain the batch ID.\n")
    vcs(root, "add", "design.md")
    vcs(root, "commit", "-qm", "contract")
    return root
