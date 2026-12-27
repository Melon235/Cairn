"""Keep the 17 earlier diagnostics separate from the 120 new questions."""

import pytest

from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.service import MemoryService
from cloud.codex.p18.questions import LIMIT, ROOTS
from tests.integration.p18_search import display, source_tree

from retrieval import EXPECTED, SYMPTOMS  # isort: skip
from transfer import QUESTIONS, declared  # isort: skip

PRIOR = {
    "dotenv": [(SYMPTOMS[k][1], EXPECTED[k]) for k in ("paths", "empty")],
    "sqlite": [
        (text, ("sqlite_utils/cli.py", "sqlite_utils/db.py"))
        for text in (
            "在数据库表格添加一列，原记录保持不变。",
            "命令行插入多行记录时允许指定主键。",
            "按主键更新数据库中的已有记录。",
        )
    ],
}


@pytest.mark.parametrize("project", ROOTS)
def test_earlier_diagnostics(tmp_path, project):
    repo, cfg, revision = source_tree(tmp_path, project)
    service = MemoryService(load(cfg))

    def compare(group, n, text, targets):
        req = Recall(task=text, details=True, max_bytes=LIMIT["G"])
        for method in ("terms", "guided"):
            view = display(service, repo, method, req)
            shown = [e["title"] for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]
            for i, target in enumerate(targets, 1):
                assert (repo / target).is_file()
                print(
                    "COMPAT",
                    project,
                    group,
                    n,
                    i,
                    method,
                    shown.index(target) + 1 if target in shown else 0,
                    flush=True,
                )

    for n, (text, module, symbol) in enumerate(QUESTIONS[project], 1):
        path = f"{ROOTS[project]}/{module}.py"
        declared(repo, path, symbol)
        compare("transfer", n, text, [path])
    for n, (text, paths) in enumerate(PRIOR.get(project, ()), 1):
        compare("paired", n, text, paths)
    assert service.store.head() == revision
