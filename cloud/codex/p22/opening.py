"""Validate a single source line actually returned by dsh, independent of relevance."""

import re

from cairn.safety import scan
from cloud.codex.p21.core import exact, need, sha


def request(first):
    # The script sees exactly the displayed locator. No issue ID, gold path, code
    # search, origin patch or feedback is used to pick the line.
    need(first["kind"] == "IMPLEMENTATION_FACT")
    mark = re.match(r"[\w.]+:([1-9]\d{0,6})(?=\D|$)", first["text"])
    need(mark)
    return dict(file_path=first["title"], offset=int(mark[1]), limit=1)


def receipt(path, body, number):
    lines = body.decode("utf-8-sig").split("\n")
    need(type(number) is int and 1 <= number <= len(lines))
    line = lines[number - 1].removesuffix("\r")
    need(line.strip() and len(line.encode()) <= 1800)
    scan(line.encode())
    return [sha(path.encode()), sha(body), number, sha(line.encode())]


def checked(first, repo, body, returned):
    page = request(first)
    path = page["file_path"]
    n = page["offset"]
    result = receipt(path, body, n)
    header, sep, rest = returned.partition("\n<type>file</type>\n<content>\n")
    need(sep and header in (f"<path>{repo / path}</path>", f"<path>{path}</path>"))
    row, sep, tail = rest.partition("\n")
    need(sep and row.startswith(f"{n}: ") and "</content>" in tail)
    exact(sha(row.removeprefix(f"{n}: ").removesuffix("\r").encode()), result[3])
    return result


def validate(data, tree):
    candidates = data["candidate"]["candidates"]
    if not candidates:
        exact(data["opened"], [])
        return
    (item,) = data["opened"]
    (path,) = [p for p in tree if sha(p.encode()) == candidates[0][0]]
    exact(item, receipt(path, tree[path], item[2]))
