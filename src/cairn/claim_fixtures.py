"""The only inputs allowed at the ChangeRequest.model_validate endpoint."""

import re
from typing import Any


def dimensions(key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for word in key.split("_"):
        part = re.fullmatch(r"(paths|modules|concepts)-(0|[1-9][0-9]{0,2})", word)
        if not part or part[1] in counts or int(part[2]) > 256:
            raise ValueError("unsupported fixture")
        counts[part[1]] = int(part[2])
    return counts


def fixture(key: str) -> dict[str, Any]:
    counts = dimensions(key)
    return {
        "project_id": "demo",
        "workspace_id": "study",
        "change_id": "test",
        "idempotency_key": "test",
        "expected_memory_revision": "a" * 40,
        "summary": "scope boundary",
        "code_snapshot": {
            "head_commit": "b" * 40,
            "dirty_patch_sha256": None,
            "untracked_manifest_sha256": None,
            "captured_at": "2026-01-01T00:00:00Z",
            "validation_state": "source_checked",
        },
        "operations": [
            {
                "op": "create",
                "record": {
                    "kind": "IMPLEMENTATION_FACT",
                    "title": "example",
                    "body": "for validation only",
                    "scope": {
                        dim: ["m" + str(i) for i in range(n)] for dim, n in counts.items()
                    },
                    "sources": [
                        {
                            "source_id": "source",
                            "kind": "code",
                            "repo": "demo",
                            "code_commit": "b" * 40,
                            "path": "example.py",
                            "content_sha256": "c" * 64,
                        }
                    ],
                },
            }
        ],
    }
