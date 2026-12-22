"""Model-visible, bounded dsh projection. Addresses and full digests stay with the host."""

import re
from dataclasses import dataclass
from typing import Any

from .safety import canonical

Item = dict[str, Any]


def _selector(test: Item) -> str:
    path, symbol = str(test["path"]), str(test["symbol"])
    if test["runner"] == "unittest":
        return path.removesuffix(".py").replace("/", ".") + "." + symbol
    return path + "::" + symbol.replace(".", "::")


def _evidence(item: Item, examples: dict[str, str]) -> Item:
    # Hide machine-only pins, never preconditions, exceptions or stale-source warnings.
    visible = {
        k: v for k, v in item.items() if k not in {"id", "version", "atlas_rank", "intents"}
    }
    if visible["sources"] == [visible["title"]]:
        del visible["sources"]
    tests = item.get("tests", [])
    if tests:
        visible["tests"] = [
            {
                k: v
                for k, v in test.items()
                if k != "content_sha256" and not (k == "symbol" and "check_label" in test)
            }
            for test in tests
        ]
    if not item.get("diagnosis"):
        return visible
    diagnosis = visible["diagnosis"] = dict(item["diagnosis"])
    if any(
        test["runner"] in ("pytest", "unittest")
        and diagnosis.get("regression") == _selector(test)
        for test in tests
    ):
        del diagnosis["regression"]
    if plan := diagnosis.get("verification"):
        checks = []
        for check in plan["checks"]:
            detail = dict(check)
            if detail["failure_mode"] == diagnosis["symptom"]:
                del detail["failure_mode"]
            if ref := examples.get(detail["exercise"] + " → " + detail["expected"]):
                # The exact example is already visible on a cited page of this record.
                del detail["exercise"], detail["expected"]
                detail["exercise_and_expected"] = ref
            checks.append(detail)
        unique = [
            v for v in plan["invariants"] if not any(v == c["expected"] for c in plan["checks"])
        ]
        diagnosis["verification"] = {"checks": checks}
        if unique:
            diagnosis["verification"]["invariants"] = unique
    return visible


@dataclass(frozen=True)
class Budget:
    limit: int
    host: bool
    check_root: str | None = None

    def labels(self, tests: list[Item]) -> None:
        if not self.check_root:
            return
        prefix = self.check_root + "/"
        for test in tests:
            path = test["path"]
            if (
                test["runner"] != "unittest"
                or test["action"] == "REVIEW_SOURCE"
                or not path.startswith(prefix)
                or path.endswith("/__init__.py")
                or not re.fullmatch(
                    r"(?:[a-zA-Z_]\w*/)*[a-zA-Z_]\w*\.py", path[len(prefix) :], re.ASCII
                )
                or not re.fullmatch(r"[a-zA-Z_]\w*\.test_\w+", test["symbol"], re.ASCII)
            ):
                continue
            test["check_label"] = _selector({**test, "path": path[len(prefix) :]})

    def fits(self, info: Item) -> bool:
        if self.host and len(canonical(info)) > 32768:
            return False
        return len(canonical(self.view(info))) <= self.limit

    def view(self, info: Item) -> Item:
        if not self.host:
            return info
        # Aliases are one-based and stable for the entire turn. Detail reads
        # resolve through the original (id, version, snapshot), never a title.
        labels = {
            (entry["id"], entry["version"]): prefix + str(i)
            for prefix, key in (("R", "rules"), ("E", "evidence"))
            for i, entry in enumerate(info[key], 1)
        }
        pages = []
        examples: dict[str, dict[str, str]] = {}
        for i, page in enumerate(info["wiki"], 1):
            refs = []
            for r in page["references"]:
                label = labels[r["memory_id"], r["record_version"]]
                refs.append({"ref": label, "source_ids": r["source_ids"]})
                examples.setdefault(label, {})[page["body"]] = f"W{i}"
            pages.append(
                {
                    **{
                        k: page[k]
                        for k in ("title", "section_id", "section_title", "body", "authority")
                    },
                    "references": refs,
                }
            )
        view = {
            k: info[k]
            for k in ("ranking", "degraded", "partial", "rules", "minimum", "entries", "links")
            if k in info
        }
        view["wiki"] = pages
        view["evidence"] = [
            _evidence(r, examples.get(f"E{i}", {})) for i, r in enumerate(info["evidence"], 1)
        ]
        if info.get("more"):
            view["more"] = [
                {k: v for k, v in item.items() if k not in {"id", "version"}}
                for item in info["more"]
            ]
        return view
