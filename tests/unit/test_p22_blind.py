"""Synthetic cases only. The public tests never access a held-out task, solution or label."""

import io
import tarfile
from copy import deepcopy

import pytest

from cloud.codex.p20.blind import packet
from cloud.codex.p21.core import Stop, digest, put, save, sha
from cloud.codex.p22 import field, fieldscore, selection, upstream


def observation(name="django/billing.py"):
    measure = dict(view="8" * 64, size=88, candidates=[[sha(name.encode()), 33]])
    return dict(
        status="OK",
        row=dict(
            arm="G",
            input=digest("x"),
            shown=1,
            route="SYMBOL",
            messages=2,
            detail=1,
            **{k: deepcopy(measure) for k in field.METHODS},
        ),
    )


def test_one_unlabelled_tree_no_foreign_member(tmp_path):
    base = tmp_path / "01"
    dest = base / "code" / "django"
    dest.mkdir(mode=0o700, parents=True)
    for folder in (base, base / "code"):
        folder.chmod(0o700)
    tree = {"django/billing.py": b"def total(): pass\n"}
    put(dest / "billing.py", tree["django/billing.py"])
    record = dict(ordinal=1, task="x", project=selection.DJ, tree=packet.inventory(tree))
    save(base / "request.json", record)
    assert field.subject(base, 1) == (record, tree, "django")
    field.validate(observation(), "x", tree)
    (dest / "link.py").symlink_to("billing.py")
    with pytest.raises(Stop):
        field.subject(base, 1)


@pytest.mark.parametrize(
    "issue",
    [
        "id",
        "messages",
        "size",
        "order",
        "other",
        "wrong_arm",
        "wrong_task",
        "unknown",
        "empty",
        "invalid",
    ],
)
def test_require_the_actual_projection(issue):
    item = observation()
    row = item["row"]
    info = row["candidate"]
    if issue == "id":
        info["candidates"][0][0] = "6" * 64
    if issue == "messages":
        row["messages"] = 1
    if issue == "size":
        row["guided"]["size"] = 3673
    if issue == "order":
        info["candidates"] *= 2
    if issue == "other":
        info["candidates"][0][1] = 89
    if issue == "wrong_arm":
        row["arm"] = "B"
    if issue == "wrong_task":
        row["input"] = digest("another")
    if issue == "unknown":
        row["target"] = "irrelevant"
    if issue == "empty":
        row["candidate"]["candidates"] = []
    if issue == "invalid":
        item["status"] = "BLOCKED"
    with pytest.raises(Stop):
        field.validate(item, "x", {"django/billing.py": b""})


def test_no_target_filter_or_zero_cost_for_failed_record():
    tree = {"django/billing.py": b""}
    case = dict(text="x", target="outside.py", project=selection.DJ)
    row = fieldscore.row(1, case, tree, observation())
    assert (
        not row["within"] and row["candidate"]["rank"] == 0 and row["candidate"]["other"] == 33
    )
    aborted = fieldscore.row(2, case, tree, dict(status="INTERRUPTED"))
    assert aborted["candidate"]["count"] == "" and aborted["requests"] is None
    values = fieldscore.group([row, aborted])
    assert values["out_of_scope"] == 2 and not values["eligible"]
    assert values["counts"]["candidate"]["technical"] == 1
    assert values["counts"]["candidate"]["wrong_only"] == 1
    assert values["counts"]["candidate"]["empty"] == 0


def sample():
    tree = {"django/billing.py": b""}
    projects = [selection.DJ] * 12 + [
        k for k, v in selection.QUOTAS.items() if k in field.confirm.ROOTS for _ in range(v)
    ]
    rows = []
    for n, project in enumerate(projects, 1):
        row = fieldscore.row(
            n, dict(project=project, text="x", target=next(iter(tree))), tree, observation()
        )
        row["files"] = 130 + int(n <= 12)
        rows.append(row)
    return rows


def test_never_pool_away_a_loss_or_wrong_only_increase():
    rows = sample()
    assert fieldscore.summarize(rows)["replacement_retest"]
    rows[0]["guided"].update(rank=0, other=33)
    rows[12]["candidate"].update(rank=0, other=33)
    data = fieldscore.summarize(rows)
    assert not data["replacement_retest"]
    assert data["ranges"]["django"]["pairs"]["guided"]["1"]["candidate_only"] == 1
    assert data["ranges"]["packages"]["pairs"]["guided"]["1"]["baseline_only"] == 1
    rows[13]["candidate"].update(rank=2, count=2, other=33)
    group = fieldscore.summarize(rows)["ranges"]["packages"]
    assert group["counts"]["candidate"]["top5"] == 17
    assert group["counts"]["candidate"]["first_wrong"] == 2
    assert group["counts"]["candidate"]["wrong_only"] == 1


def test_untrusted_archive_paths_are_rejected(tmp_path):
    version = "e" * 40
    archive = tmp_path / "dummy.tar.gz"
    with tarfile.open(archive, "w:gz") as stream:
        root = tarfile.TarInfo("django-" + version)
        root.type = tarfile.DIRTYPE
        stream.addfile(root)
        entry = tarfile.TarInfo(root.name + "/django/../../outside")
        entry.size = 1
        stream.addfile(entry, io.BytesIO(b"x"))
    with pytest.raises((ValueError, RuntimeError, AssertionError)):
        upstream.unpack(archive, version, tmp_path / "work")
    assert not (tmp_path / "outside").exists()


def test_prediction_checkpoint_is_single_assignment(tmp_path):
    p = tmp_path / "proof"
    field.commit(p, dict(proof="unit"))
    with pytest.raises(FileExistsError):
        field.commit(p, dict(proof="replacement"))
    assert field.sealed(p) == dict(proof="unit")
    p.chmod(0o600)
    with pytest.raises(Stop):
        field.sealed(p)


def test_verified_needs_both_sides_and_all_controls():
    runs = [
        dict(
            n=n,
            defects=1 + int(n <= 3),
            controls=2,
            outcome="VERIFIED",
            old_phase="RAN",
            fixed_phase="RAN",
            old_pass=0,
            old_fail=1 + int(n <= 3),
            old_error=0,
            fixed_pass=1 + int(n <= 3),
            fixed_fail=0,
            fixed_error=0,
            fixed_control_pass=2,
            old_control_pass=2,
            old_extra=0,
            fixed_extra=0,
        )
        for n in range(1, 13)
    ]
    assert upstream.summarize(runs)["all_verified"]
    for change in [
        dict(fixed_control_pass=1),
        dict(old_pass=1),
        dict(fixed_extra=1),
        dict(old_phase="PATCH"),
    ]:
        with pytest.raises(Stop):
            upstream.summarize([dict(runs[0], **change), *runs[1:]])


def test_no_duplicate_observation_after_uncertain_exit(tmp_path, monkeypatch):
    source = tmp_path / "inputs"
    observed = tmp_path / "observed"
    observed.mkdir(mode=0o700)
    files = {"django/billing.py": b"def total(): pass\n"}
    records = []
    for n in (1, 2):
        folder = source / f"{n:02}"
        (folder / "code/django").mkdir(parents=True)
        for p in (source, folder, folder / "code", folder / "code/django"):
            p.chmod(0o700)
        put(folder / "code/django/billing.py", files["django/billing.py"])
        item = dict(ordinal=n, tree=packet.inventory(files), task="x", project=selection.DJ)
        save(folder / "request.json", item)
        records.append(item)
    monkeypatch.setattr(field, "SUBJECTS", source)
    monkeypatch.setattr(field, "CASES", (1, 2))
    monkeypatch.setattr(field, "INPUTS", digest(records))
    monkeypatch.setattr(field, "version", lambda: "1" * 64)
    called = []

    def visit(data, tree, scope):
        called.append(data["ordinal"])
        if data["ordinal"] == 1:
            raise SystemExit(2)
        return dict(observation=observation(), image={"wheel": "unit"})

    monkeypatch.setattr(field, "live", visit)
    with pytest.raises(SystemExit):
        field.open_chain(observed, observe=True)
    assert called == [1] and not (observed / "complete.json").exists()
    with pytest.raises(FileNotFoundError):
        field.open_chain(observed)
    marker, rows = field.open_chain(observed, observe=True)
    assert called == [1, 2] and marker["count"] == 2
    assert [r["status"] for _, r in rows] == ["INTERRUPTED", "OK"]
    assert field.open_chain(observed, observe=True) == (marker, rows)
    assert called == [1, 2]
    monkeypatch.setattr(field, "version", lambda: "2" * 64)
    with pytest.raises(Stop):
        field.open_chain(observed, observe=True)
    assert called == [1, 2]
