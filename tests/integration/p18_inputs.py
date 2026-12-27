"""An authentic upstream release need not qualify as a probe or client input."""

import sys
from pathlib import Path

import pytest

import cairn
from cairn.errors import CairnError
from cairn.safety import scan
from cloud.codex.p18.tasks.catalogue import PROJECT, distribution
from cloud.codex.p18.tasks.inputs import check_web, materials


def test_release_not_admitted_as_client_context():
    assert Path(cairn.__file__).resolve().is_relative_to(sys.prefix)
    bottle = check_web(Path("/extra"))
    assert len(bottle) == 47
    with pytest.raises(CairnError, match="SECRET_DETECTED"):
        scan(bottle["bottle.py"])
    for project in ("dotenv", "sqlite"):
        assert materials.verify(Path("/input"), project)
    print("REJECTED_SENSITIVE_SOURCE", flush=True)


@pytest.mark.parametrize("app", PROJECT)
def test_packaging_boundary(app):
    for n in range(5):
        files = distribution(app, n)
        assert set(files) == {app + ".py", "pyproject.toml"}
        for data in files.values():
            scan(data)
