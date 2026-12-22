"""Demonstrate sensitivity to behavior while allowing different implementations."""

# Reference sources, with one behavioral error per case. All entry points remain.
DEFECTS = {
    "H01": (
        "slot_drift",
        "mapping.py",
        "revision_id is None or slot.revision_id != revision_id",
        "revision_id is None",
    ),
    "H02": (
        "oversized_page",
        "milvus.py",
        "or len(response) > batch_size\n",
        "or len(response) > batch_size + 1\n",
    ),
    "H03": ("ignore_confound", "manifests.py", "accepted=not reasons", "accepted=True"),
    "H04": (
        "ignore_deletions",
        "readiness_collector.py",
        "and sync_result.failed_deletions == 0",
        "and True",
    ),
    "H05": (
        "first_instead_of_final",
        "replay.py",
        "selected_attempts = [attempts[-1]]",
        "selected_attempts = [attempts[0]]",
    ),
    "H06": (
        "ignore_instance",
        "mineru.py",
        "allow_real_layout=self._allow_real_layout",
        "allow_real_layout=False",
    ),
    "X01": ("ignore_ttl", "redis.py", "ttl = _positive_integer(ttl_seconds)", "ttl = 15"),
    "X02": ("flat_lists", "markdown.py", "depth=indent // 2", "depth=0"),
    "X03": ("duplicate_row", "verification.py", "if observed.chunk_id in seen:", "if False:"),
    "X04": (
        "stale_marker",
        "publication.py",
        "set_query_cache_invalidation_required(True)",
        "set_query_cache_invalidation_required(False)",
    ),
    "X05": (
        "lexical_tie",
        "fusion.py",
        "(-item[0], item[1], item[2])",
        "(-item[0], item[2], item[1])",
    ),
    "X06": (
        "no_retry",
        "subgraph.py",
        "if attempt <= services.profile.max_regenerations:",
        "if False:",
    ),
}


def replace(ref, name, old, new):
    (path,) = [key for key in ref if key.endswith("/" + name)]
    assert ref[path].count(old.encode()) == 1, path
    return {**ref, path: ref[path].replace(old.encode(), new.encode())}


def variants(case, ref):
    label, name, old, new = DEFECTS[case]
    yield label, False, replace(ref, name, old, new)
    if case == "X05":
        # Python's stable sort composes the same order from least to most important.
        yield (
            "stable_sort",
            True,
            replace(
                ref,
                name,
                "fused.sort(key=lambda item: (-item[0], item[1], item[2]))",
                "fused.sort(key=lambda row: row[2])\n    fused.sort(key=lambda row: row[1])\n    fused.sort(key=lambda row: row[0], reverse=True)",
            ),
        )
    if case == "H05":
        yield (
            "no_ledger_lock",
            False,
            replace(ref, "artifacts.py", "fcntl.flock(stream.fileno(), fcntl.LOCK_EX)", "pass"),
        )
    if case == "H03":
        yield (
            "no_append_lock",
            False,
            replace(ref, "manifests.py", "fcntl.flock(stream.fileno(), fcntl.LOCK_EX)", "pass"),
        )
