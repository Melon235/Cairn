"""One published test, three source files, no references, network or real deployment."""

import ast
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.development.flash.pilot.check_minimum import admit, observe, sha


def safe_change(original, changed):
    if admit(original, changed):
        return True
    # Extend only the fixed string-method allowlist. Validate the surrounding
    # bytes against the exact signature before normalizing the syntax tree.
    if len(changed) > 1024 or not changed.startswith(
        original.split(b"return ", 1)[0] + b"return "
    ):
        return False
    try:
        node = ast.parse(changed.decode())
        for item in ast.walk(node):
            if isinstance(item, ast.Attribute) and item.attr in {
                "rpartition",
                "rfind",
                "split",
                "rsplit",
            }:
                item.attr = "partition"
        return admit(original, ast.unparse(node).encode())
    except (ValueError, SyntaxError, RecursionError):
        return False


def fileset(original, updates, editable):
    if updates.keys() - set(editable) or any(
        not safe_change(original[name].encode(), source.encode())
        for name, source in updates.items()
    ):
        raise ValueError("Change only the return expressions")
    return {k: v.encode() for k, v in (original | updates).items()}


def check(config, repo):
    original = config["files"]
    updates = config["changes"]
    files = fileset(original, updates, config["editable"])
    if config["action"] == "edit":
        return dict(admitted=True)
    minimum = config["minimum"]
    test = minimum["test"]
    if sha(files[test["path"]]) != test["content_sha256"]:
        raise ValueError("Wrong published test")
    if any((repo / path).read_bytes() != data for path, data in files.items()):
        raise ValueError("Unexpected file contents")
    selector = test["path"] + "::" + test["symbol"]
    return observe(repo, {"app/__init__.py": b"", **files}, selector, minimum["expected_cases"])


if __name__ == "__main__":
    payload = json.loads(sys.stdin.buffer.read(65536))
    print(json.dumps(check(payload, Path.cwd())))
