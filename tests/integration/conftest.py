import os

import pytest

from cairn.binding import bind
from cairn.service import MemoryService


@pytest.fixture
def service(tmp_path, repo):
    if not os.getenv("CAIRN_DSN"):
        pytest.fail("Use a dedicated PostgreSQL database. CAIRN_DSN must be set.")
    bound = bind(tmp_path / "cfg", tmp_path / "home", repo, "shop", "dev")
    service = MemoryService(bound)
    service.db.migrate()
    return service
