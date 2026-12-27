"""Build pinned upstream libraries, then test real installed applications in separate guests."""

import base64
import configparser
import csv
import hashlib
import io
import json
import os
import socket
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path[:0] = ["/cases", "/ops"]
import run  # noqa: E402
from catalogue import (  # noqa: E402
    PRODUCTS,
    distribution,
    fingerprint,
    script,
    tickets,
    version,
)
from inputs import HERE, PREVIOUS, check_web, materials, require, sha, toolset  # noqa: E402
from mutations import FAULTS  # noqa: E402

LEGACY = Path("/input")
EXTRA = Path("/extra")
PROJECTS = ("bottle", "dotenv", "sqlite")
TOTAL = {"dotenv": 219, "sqlite": 1011, "bottle": 377}
WHEELS = {
    "dotenv": "93a5370239122a8c2b0f5cd6097d1ba2d9c42b954f09d5ff615d24168ca7be74",
    "sqlite": "42a5ba93e01f3e2d486af240fa77133e4cd859ce1aa505738a9d9662b51fbe73",
    "bottle": "b4478464339d5c9b9bb2267e79bd83b769c58db85a190bd63ed08494dbb89430",
}


def launch(project, phase, mounts):
    require("/prior.py" not in mounts, "Duplicate runner")
    run.HERE = HERE
    return run.launch(project, phase, {**mounts, "/prior.py": PREVIOUS / "guest.py"})


def wheel_record(archive, metadata):
    """Validate the member/byte inventory separately from the pinned source and entry point."""
    record = metadata + "RECORD"
    contents = archive.read(record).decode()
    rows = list(csv.reader(io.StringIO(contents), strict=True))
    names = archive.namelist()
    require(
        len(rows) == len(names) == len({r[0] for r in rows})
        and {r[0] for r in rows} == set(names),
        "Incomplete wheel record",
    )
    for name, checksum, size in rows:
        if name == record:
            require(not checksum and not size, "Unexpected self-reference")
            continue
        body = archive.read(name)
        expected = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).decode().rstrip("=")
        require(
            checksum == "sha256=" + expected and size == str(len(body)), "Wheel record mismatch"
        )


def single(out, package, tags, module, script, src):
    """Single-module wheels with exactly one declared console entry point."""
    (wheel,) = out.iterdir()
    require(
        wheel.name == f"{package}-{tags}-none-any.whl"
        and wheel.is_file()
        and not wheel.is_symlink()
        and wheel.stat().st_nlink == 1
        and wheel.stat().st_size < 1_000_000,
        "Invalid wheel",
    )
    paths = {module + ".py"}
    if module == "bottle":
        paths.add(package + ".data/scripts/bottle.py")
    metadata = package + ".dist-info/"
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)) < 24, "Duplicate member")
        require({n for n in names if n.endswith(".py")} == paths, "Unexpected modules")
        for member in archive.infolist():
            name = member.filename
            require(
                not Path(name).is_absolute()
                and name == str(Path(name))
                and ".." not in Path(name).parts
                and "\\" not in name
                and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG)
                and member.file_size < 1_000_000
                and (name.startswith(metadata) or name in paths),
                "Invalid package path",
            )
        data = (src / (module + ".py")).read_bytes()
        require(archive.read(module + ".py") == data, "Corrupt package")
        if module == "bottle":
            legacy = archive.read(package + ".data/scripts/bottle.py")
            require(
                legacy == data or legacy == b"#!python\n" + data.split(b"\n", 1)[1],
                "Script drift",
            )
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.optionxform = str
        cfg.read_string(archive.read(metadata + "entry_points.txt").decode())
        require(
            cfg.sections() == ["console_scripts"]
            and dict(cfg["console_scripts"]) == {script: module + ":main"},
            "CLI drift",
        )
        wheel_record(archive, metadata)
    return sha(wheel.read_bytes())


def release(root, project, verify_tests):
    src, out, public = root / "src", root / "dist", root / "original"
    if project == "bottle":
        raw = check_web(EXTRA)
        wheels = root / "wheels"
        run.put(wheels, toolset(LEGACY, EXTRA))
        tests = "test/"
    else:
        raw = materials.verify(LEGACY, project)
        wheels = run.toolchain(project, root)
        tests = "tests/"
    run.put(src, {p: v for p, v in raw.items() if not p.startswith(tests)})
    run.put(public, {p.removeprefix(tests): v for p, v in raw.items() if p.startswith(tests)})
    out.mkdir()
    launch(project, "build", {"/source": src, "/out": out, "/wheels": wheels})
    if project == "bottle":
        digest = single(out, "bottle-0.13.4", "py2.py3", "bottle", "bottle", src)
    else:
        digest = run.validate_artifact(out, project, src)
    require(digest == WHEELS[project], "Upstream release drift")
    mounts = {"/artifact": out, "/wheels": wheels}
    if verify_tests:
        original = dict(mounts, **{"/public": public})
        if project == "sqlite":
            original.update({"/headers": root / "headers", "/docs": src / "docs"})
        result = launch(project, "upstream", original)
        print("UPSTREAM", project, digest, result["counts"], result["failures"][:8], flush=True)
        require(
            result == dict(exit=0, counts={"passed": TOTAL[project]}, failures=[]), "Regression"
        )
    return mounts, digest


def rebuild():
    for project in PROJECTS:
        digests = []
        for _ in range(3):
            with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                _, digest = release(Path(tmp), project, True)
                digests.append(digest)
        require(len(set(digests)) == 1, "Upstream wheel drift")
        print("REBUILT", project, len(digests), digests[0], flush=True)


def build_product(root, project, app, wheels, step, change=None):
    files = distribution(app, step, change)
    src, out = root / "src", root / "dist"
    run.put(src, files)
    out.mkdir()
    launch(project, "build", {"/source": src, "/wheels": wheels, "/out": out})
    digest = single(out, f"cairn_p18_{app}-{version(step)}", "py3", app, script(app), src)
    return out, digest, fingerprint(files)


def verify_result(report, wanted):
    require(set(report) == {"prior", "upgrade", "fresh"}, "Missing observations")
    for mode, expected in (("prior", "PASS"), ("upgrade", wanted), ("fresh", wanted)):
        outcome = report[mode]
        if outcome.get("result") != expected:
            print(
                "REJECTED",
                mode,
                expected,
                outcome["result"],
                outcome.get("fault"),
                outcome.get("frames"),
                flush=True,
            )
            raise ValueError("Unanticipated acceptance result")
        require(
            set(outcome) == {"result", "calls"}
            and type(outcome["calls"]) is int
            and outcome["calls"] >= int(mode != "prior"),
            "Invalid observations",
        )
    return sum(o["calls"] for o in report.values())


def line(root, app, project, mounts):
    # Only one real version is inherited. No baseline or fault can advance a line.
    catalog = tickets()
    previous, old_digest, _ = build_product(
        root / "initial", project, app, mounts["/wheels"], 0
    )
    for step in range(1, 5):
        task = catalog[app, step]
        work = root / str(step)
        current, ref_digest, ref_files = build_product(
            work / "solution", project, app, mounts["/wheels"], step
        )
        changed, bad_digest, _ = build_product(
            work / "fault", project, app, mounts["/wheels"], step, FAULTS[task["fault"]]
        )
        require(len({old_digest, ref_digest, bad_digest}) == 3, "Duplicate builds")
        entries = [catalog[app, k]["entry"] for k in range(1, step + 1)]
        run.put(
            work, {"case.json": json.dumps(dict(app=app, step=step, entries=entries)).encode()}
        )
        checks = {
            **mounts,
            "/judge.py": HERE / "judge.py",
            "/user_test.py": HERE / "suites" / (project + ".py"),
            "/case.json": work / "case.json",
        }
        metrics = []
        for phase, artifact, expected in (
            ("previous", None, "ABSENT"),
            ("changed", changed, task["fault"]),
            ("reference", current, "PASS"),
        ):
            print("CHECK", app, step, phase, flush=True)
            view = {**checks, "/previous": previous}
            if artifact is not None:
                view["/delivery"] = artifact
            report = launch(project, phase, view)
            require(set(report) == {"prior", "upgrade"}, "Wrong upgrade roles")
            clean = launch(
                project,
                "fresh-old" if artifact is None else "fresh",
                {**checks, "/delivery": artifact or previous},
            )
            require(set(clean) == {"fresh"}, "Wrong fresh role")
            report.update(clean)
            metrics.append(verify_result(report, expected))
        print(
            "ACCEPTED",
            app,
            step,
            task["fault"],
            ref_files,
            old_digest,
            bad_digest,
            ref_digest,
            *metrics,
            flush=True,
        )
        previous, old_digest = current, ref_digest


def applications(project):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        mounts, digest = release(root / "upstream", project, False)
        print("DEPENDENCY", project, digest, flush=True)
        for app in PRODUCTS[project]:
            line(root / app, app, project, mounts)


def main(group):
    require(
        __debug__
        and {n for _, n in socket.if_nameindex()} == {"lo"}
        and not Path("/run/docker.sock").exists()
        and HERE == Path("/cases")
        and PREVIOUS == Path("/ops"),
        "Private guest required",
    )
    if group == "materials":
        rebuild()
    elif group == "integrity":
        from integrity import check

        check(EXTRA, LEGACY, run.toolchain, build_product, single, verify_result)
    elif group in PROJECTS:
        applications(group)
    else:
        raise ValueError("Unexpected group")
    print("CLEAN", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main(sys.argv[1])
