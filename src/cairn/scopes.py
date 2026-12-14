"""Common task-path matching and conservative relationship witnesses."""

from fnmatch import fnmatchcase

from .models import Scope

MAX_PATH_PAIRS = 256


def path_matches(path: str, pattern: str) -> bool:
    """A single star stays within a component. A double star spans zero or more."""
    parts = path.split("/")
    reachable = {0}
    for spec in pattern.split("/"):
        if not reachable:
            return False
        if spec == "**":
            reachable = set(range(min(reachable), len(parts) + 1))
        else:
            reachable = {
                i + 1 for i in reachable if i < len(parts) and fnmatchcase(parts[i], spec)
            }
    return len(parts) in reachable


def compatible(left: Scope, right: Scope) -> bool:
    """Require an explicit overlap witness unless an endpoint is project-wide."""
    if any(not (s.modules or s.concepts or s.paths) for s in (left, right)):
        return True
    if set(left.modules).intersection(right.modules) or set(left.concepts).intersection(
        right.concepts
    ):
        return True
    first, second = set(left.paths), set(right.paths)
    if first & second or (first and second and "**" in first | second):
        return True
    if len(first) * len(second) > MAX_PATH_PAIRS:
        return False
    for a in first:
        for b in second:
            # Concrete path vs glob, or a literal directory subtree.
            for path, pattern in ((a, b), (b, a)):
                if not any(char in path for char in "*?[]") and path_matches(path, pattern):
                    return True
                if (
                    pattern.endswith("/**")
                    and not any(c in pattern[:-3] for c in "*?[]")
                    and path.startswith(pattern[:-2])
                ):
                    return True
    return False
