"""Pinned public inputs. Only the explicit --download path has network access."""

import argparse
import hashlib
import json
import os
import stat
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE / "materials.json").read_bytes())
PUBLIC = Path("/workspace/cairn-p17-input")


def require(test, label):
    if not test:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def regular(root, relative):
    path = root / relative
    require(
        path.is_relative_to(root)
        and path.resolve() == path
        and path.is_file()
        and not path.is_symlink()
        and path.stat().st_nlink == 1,
        "Invalid material path",
    )
    return path


def selected(source, project):
    """No extraction of links, package metadata, Git objects or unlisted files."""
    config = MANIFEST[project]
    result = {}
    archive = regular(source, config["package"])
    require(sha(archive.read_bytes()) == config["files"][archive.name], "Source hash")
    prefix = archive.name.removesuffix(".tar.gz") + "/"
    with tarfile.open(archive, "r:gz") as package:
        for member in package:
            if not member.name.startswith(prefix):
                continue
            name = member.name.removeprefix(prefix)
            if name not in config["blobs"]:
                continue
            require(
                member.isfile() and name not in result and member.size <= 2_000_000,
                "Invalid release entry",
            )
            result[name] = package.extractfile(member).read()
    for name, checksum in config.get("extra", {}).items():
        body = regular(source / "extra", name).read_bytes()
        require(name not in result and sha(body) == checksum, "Supplement hash")
        result[name] = body
    require(result.keys() == config["blobs"].keys(), "Release incomplete")
    for name, body in result.items():
        require(
            not Path(name).is_absolute()
            and not set(Path(name).parts) & {".git", ".."}
            and git_blob(body) == config["blobs"][name],
            "Git source mismatch",
        )
    return result


def verify(base, project):
    config = MANIFEST[project]
    root = base / project
    expected = dict(config["files"])
    expected.update({"extra/" + name: d for name, d in config.get("extra", {}).items()})
    require(root.resolve() == root and root.is_dir(), "Missing inputs")
    seen = set()
    for path in root.rglob("*"):
        require(not path.is_symlink(), "Links refused")
        if path.is_dir():
            continue
        relative = str(path.relative_to(root))
        require(
            relative in expected
            and sha(regular(root, relative).read_bytes()) == expected[relative],
            "Unexpected file or digest",
        )
        seen.add(relative)
    require(expected.keys() == seen, "Incomplete offline inputs")
    return selected(root, project)


def get(url):
    parts = urlsplit(url)
    require(
        parts.scheme == "https"
        and parts.netloc
        in {
            "pypi.org",
            "files.pythonhosted.org",
            "raw.githubusercontent.com",
            "www.sqlite.org",
        }
        and not (parts.fragment or parts.query),
        "Public origins only",
    )
    return subprocess.check_output(
        [
            "/usr/bin/curl",
            "-qfsS",
            "--proto",
            "=https",
            "--max-time",
            "45",
            "--retry",
            "2",
            url,
        ],
        stdin=subprocess.DEVNULL,
        timeout=150,
        env={
            k: v
            for k, v in os.environ.items()
            if k in {"HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
        },
    )


def url_for(config, name, checksum):
    if name == "sqlite-amalgamation-3470000.zip":
        return "https://www.sqlite.org/2024/" + name
    if name.startswith("extra/"):
        return (
            "https://raw.githubusercontent.com/"
            + config["project"]
            + "/"
            + config["commit"]
            + "/"
            + name.removeprefix("extra/")
        )
    dist, version = name.removesuffix(".tar.gz").split("-")[:2]
    dist = dist.replace("_", "-").lower()
    data = json.loads(get(f"https://pypi.org/pypi/{dist}/{version}/json"))
    choices = [
        r for r in data["urls"] if r["filename"] == name and r["digests"]["sha256"] == checksum
    ]
    require(
        len(choices) == 1 and urlsplit(choices[0]["url"]).netloc == "files.pythonhosted.org",
        "Pinned download unavailable",
    )
    (artifact,) = choices
    published = datetime.fromisoformat(artifact["upload_time_iso_8601"])
    if name.endswith(".whl"):
        require(
            published <= datetime.fromisoformat(config["dependency_cutoff"]),
            "Future dependency",
        )
    else:
        require(
            name == config["package"]
            and published == datetime.fromisoformat(config["source_published"]),
            "Release timestamp",
        )
    return artifact["url"]


def download(project):
    config = MANIFEST[project]
    root = PUBLIC / project
    paths = dict(config["files"])
    paths.update({"extra/" + name: d for name, d in config.get("extra", {}).items()})
    for name, checksum in paths.items():
        path = root / name
        require(path.resolve() == path and path.is_relative_to(PUBLIC), "Unexpected path")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (PUBLIC, root, path.parent):
            meta = folder.stat()
            require(
                meta.st_uid == os.getuid() and stat.S_IMODE(meta.st_mode) == 0o700,
                "Private directory required",
            )
        if path.exists():
            require(
                sha(regular(root, name).read_bytes()) == checksum,
                "Refusing a changed input",
            )
            continue
        data = get(url_for(config, name, checksum))
        require(sha(data) == checksum, "Bad download")
        with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)


if __name__ == "__main__":
    os.umask(0o077)
    args = argparse.ArgumentParser()
    args.add_argument("--download", action="store_true")
    options = args.parse_args()
    require(not os.getenv("GITHUB_ACTIONS"), "Cloud only")
    for project, config in MANIFEST.items():
        if options.download:
            download(project)
        files = verify(PUBLIC, project)
        print(
            "VERIFIED_INPUT",
            project,
            len(files),
            "blobs",
            sum(name.endswith(".whl") for name in config["files"]),
            "wheels",
        )
