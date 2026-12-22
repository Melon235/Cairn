"""Local synthetic controls for byte ceilings and bounded static reuse. No Git or services."""

import codecs
import tempfile
from pathlib import Path

from cairn.dsh_delivery import LocatorVerifier
from cairn.dsh_exports import locators, parse_source
from cairn.safety import MAX_FILE, sha


def source(size):
    first = codecs.BOM_UTF8 + "# 中文\n".encode() + b"#"
    last = b"\nDEFAULT_WINDOW: int = -78901\nraise RuntimeError('cannot execute')\n"
    assert len(first) + len(last) < size
    blob = first + b"." * (size - len(first) - len(last)) + last
    assert len(blob) == size
    return blob


def run(root):
    assert MAX_FILE == 2 * 1024 * 1024
    line = "DEFAULT_WINDOW:3 [constant]"
    for size in (256 * 1024, 384 * 1024, 384 * 1024 + 1, MAX_FILE - 1, MAX_FILE):
        tree = parse_source(source(size))
        assert tree is not None
        assert tuple(locators(tree, "policy.py")) == (line,)
    assert parse_source(source(MAX_FILE + 1)) is None
    cache = {}
    verifier = LocatorVerifier(root, cache)
    blob = source(MAX_FILE)
    for i in range(7):
        path = root / f"policy{i}.py"
        path.write_bytes(blob)
        lines = verifier.read(path.name, sha(blob), line)
        assert lines == ((line,) if i < 6 else ())
    assert verifier.remaining == 0 and len(cache) == 6
    next_query = LocatorVerifier(root, cache)
    assert next_query.read(path.name, sha(blob), line) == (line,)
    path.write_bytes(blob.replace(b"78901", b"78902"))
    assert not next_query.read(path.name, sha(blob), line)
    blob = source(384 * 1024 + 1)
    for i in range(17):
        path = root / f"module{i}.py"
        path.write_bytes(blob)
        assert next_query.read(path.name, sha(blob), line) == (line,)
    assert len(cache) == 16
    assert all(v == (line,) for v in cache.values())
    assert all(not key[0].startswith("policy") for key in cache)
    print(
        "Verified exact byte ceilings, BOM and UTF-8, 12 MiB read limit, digest drift, cache eviction"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder))
