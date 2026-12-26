import io
from zipfile import ZipFile

import pytest
from pydantic import ValidationError

from cairn import dsh_release
from cairn.artifacts import decode, package
from cairn.binding import bind
from cairn.claims import TestBatch as Batch
from cairn.dsh_release import ReleasePolicy, module_status
from cairn.errors import CairnError
from cairn.safety import canonical, sha


def test_pack_only_validated_members_with_fixed_metadata():
    files = {"pkg/c.py": b"PI=3", "__main__.py": b"raise ValueError"}
    blob = package(files)
    assert blob == package(dict(reversed(files.items())))
    with ZipFile(io.BytesIO(blob)) as archive:
        assert archive.namelist() == sorted(files)
        assert {n: archive.read(n) for n in archive.namelist()} == files
    for path in [
        "../module.py",
        ".git/c.py",
        "x/y.pyz",
        "/x.py",
        "env.py/../x.py",
        "app//x.py",
    ]:
        with pytest.raises(CairnError):
            package({**files, path: b""})
    with pytest.raises(CairnError):
        package({"app/__main__.py": b""})
    with pytest.raises(CairnError):
        package({"__main__.py": b'password = "dummy-credential"'})


@pytest.mark.parametrize(
    "data",
    [
        b'{"x":1,"x":2}\n',
        b'{"x":NaN}\n',
        b"[]\n",
        b"{}\n{}",
        b"{}\n{}\n",
        b"{}",
    ],
)
def test_untrustworthy_records(data):
    with pytest.raises((CairnError, ValueError)):
        decode(data, 1)


def test_exact_per_selector_coverage():
    first, second = "a" * 64, "b" * 64
    expected = [{first}, {second}]

    def status(a=first, b=second, owners=(0, 1), state="passed", ok=True, exit_code=0):
        return module_status(
            Batch.model_validate_json(
                canonical(
                    dict(
                        adapter="pytest_minimum",
                        collection_ok=ok,
                        exit_code=exit_code,
                        outcomes=[dict(case=a, status=state), dict(case=b, status="passed")],
                        owners=owners,
                    )
                )
            ),
            expected,
        )

    assert status() == "PASSED"
    assert status(state="failed", exit_code=1) == "FAILED"
    assert status(first, first) == "INCOMPLETE"
    assert status(second, first) == "INCOMPLETE"
    assert status(owners=(1, 0)) == "INCOMPLETE"
    assert status(exit_code=1) == "INCOMPLETE"
    assert status(ok=False) == "INCOMPLETE"
    assert status(state="skipped") == "INCOMPLETE"
    assert module_status(None, expected) == "INCOMPLETE"


def example_policy():
    return dict(
        schema=1,
        project_id="demo",
        workspace_id="ws",
        package_roots=["__main__.py", "app"],
        modules=[
            dict(
                key="module",
                roots=["app"],
                tests=["tests"],
                minimum=[
                    dict(
                        key="one",
                        expected_cases=["a" * 64],
                        test=dict(
                            path="tests/test.py",
                            symbol="test_one",
                            runner="pytest",
                            content_sha256=sha(b""),
                        ),
                    )
                ],
            )
        ],
        examples=[dict(key="unit", request={"value": True}, expected={"ok": True})],
    )


@pytest.mark.parametrize("bad", ["repeat", "outside", "overlap", "command", "empty", "missing"])
def test_release_policy_closed(bad):
    data = example_policy()
    if bad == "repeat":
        data["modules"] *= 2
    if bad == "outside":
        data["modules"][0]["roots"] = ["elsewhere"]
    if bad == "overlap":
        data["modules"][0]["tests"] = ["app/private"]
    if bad == "command":
        data["build"] = "python build.py"
    if bad == "empty":
        data["examples"] = []
    if bad == "missing":
        data["package_roots"] = ["app"]
    with pytest.raises(ValidationError):
        ReleasePolicy.model_validate_json(canonical(data))


def test_independent_type_comparison(monkeypatch, tmp_path):
    policy = ReleasePolicy.model_validate_json(canonical(example_policy()))
    monkeypatch.setattr(dsh_release, "run_artifact", lambda *_a, **_k: [{"ok": 1}])
    verdict = dsh_release._product(tmp_path, b"", policy.examples, float("inf"))
    assert verdict["failed"] == ["unit"]


def test_changes_during_checks_prevent_publication(monkeypatch, repo, tmp_path):
    bound = bind(tmp_path / "config", tmp_path / "home", repo, "demo", "ws")
    path = tmp_path / "policy"
    path.write_bytes(canonical(example_policy()))
    path.chmod(0o600)
    for name in ["app/a.py", "__main__.py", "tests/test.py"]:
        target = repo / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(dsh_release, "sandbox", lambda _: tmp_path)
    monkeypatch.setattr(dsh_release, "_runtime", lambda *_: "fixed")
    monkeypatch.setattr(dsh_release, "_observe", lambda *_: "PASSED")

    def swap(*_):
        (repo / "app/a.py").write_bytes(b"x=1")
        return {"status": "PASSED"}

    monkeypatch.setattr(dsh_release, "_product", swap)
    with pytest.raises(CairnError, match="REVISION_CONFLICT"):
        dsh_release.release(bound, path, sha(path.read_bytes()))
