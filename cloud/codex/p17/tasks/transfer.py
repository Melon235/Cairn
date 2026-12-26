"""Extra public search diagnostics defined after freezing the phrase list. No model scoring."""

import ast

import pytest
from discovery import INPUT, bind, commit, create, index
from handoff import local_tree
from materials import selected
from retrieval import assisted_query, inspect, rank

from cairn.git import git
from tests.integration.p17_product import cli

# One target per question. Check the named source declaration without importing project code.
QUESTIONS = {
    "dotenv": [
        ("交互式笔记本加载扩展时的入口在哪？", "ipython", "load_ipython_extension"),
        ("如何解析变量表达式中给出的默认值？", "variables", "parse_variables"),
        ("配置文件需要沿父目录向上查找，如何确定起点？", "main", "find_dotenv"),
        ("命令行列出所有变量时，怎样按名称排序？", "cli", "list_values"),
    ],
    "sqlite": [
        ("命令行新建多列唯一索引。", "cli", "create_index"),
        ("根据样本记录推断各列的类型。", "utils", "suggest_column_types"),
        ("解析日期时间时支持自定义格式。", "recipes", "parsedatetime"),
        ("列出已安装的扩展插件及版本。", "plugins", "get_plugins"),
    ],
    "cairn": [
        ("定位数据库初始化和迁移逻辑。", "db", "Database.migrate"),
        ("读取当前工作区的未提交变更和代码快照。", "code", "snapshot"),
        ("检索时如何从路径和驼峰命名中拆分词元？", "dsh_search", "terms"),
        ("归档作业发布失败后查询当前状态。", "archive_jobs", "ArchiveJobs.status"),
    ],
}
ROOTS = {"dotenv": "src/dotenv", "sqlite": "sqlite_utils", "cairn": "src/cairn"}


def declared(repo, path, name):
    module = ast.parse((repo / path).read_bytes())
    for part in name.split("."):
        (module,) = [
            x
            for x in module.body
            if isinstance(x, (ast.ClassDef, ast.FunctionDef)) and x.name == part
        ]


@pytest.mark.parametrize("project", QUESTIONS)
def test_transfer(tmp_path, project):
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    if project == "cairn":
        local_tree(repo)
        bind(tmp_path, repo, cfg, project)
    else:
        create(repo, selected(INPUT / project, project))
        bind(tmp_path, repo, cfg, "transfer" + project)
        assert (
            git(repo, "status", "--porcelain", "--untracked-files=all")
            == b"?? .cairn/project.yaml\n"
        )
        commit(repo, "Record only the public project binding marker")
    assert not git(repo, "status", "--porcelain")
    original = index(repo, cfg, ROOTS[project].split("/")[0])
    for ordinal, (question, module, symbol) in enumerate(QUESTIONS[project], 1):
        path = f"{ROOTS[project]}/{module}.py"
        declared(repo, path, symbol)
        plain = inspect(repo, cfg, "G", question)
        expanded = assisted_query(repo, cfg, question)
        # Diagnostic ceiling only. An exact operator-supplied symbol is privileged information.
        known = inspect(repo, cfg, "G", question + " " + symbol)
        print(
            "SOURCES",
            project,
            ordinal,
            *(f"{rank(view, path)}/{len(view)}" for view in (plain, expanded, known)),
            flush=True,
        )
    assert cli(repo, cfg, "status")["committed_memory_revision"] == original["memory_revision"]
    assert git(repo, "status", "--porcelain") == b""
