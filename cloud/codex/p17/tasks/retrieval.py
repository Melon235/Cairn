"""Disclosed follow-up. Inspect context only. A path from prior history cannot grant access."""

import json
import subprocess
import sys

import workflow
from discovery import INPUT, QUERIES, bind, commit, create, index
from line import TEST, public_case, target_for
from materials import selected

from cairn.dsh_recall import Recall
from cairn.git import git
from cairn.history_index.terms import aliases, expand
from tests.integration.p17_product import cli

# The Flash preset reserves 424 bytes of the first 4096 plus 512 when assisted.
LIMIT = {"G": 3672, "B": 3160}
SYMPTOMS = {
    "paths": (
        "After saving a quoted Windows path ending in a backslash, the next line disappears.",
        "带引号的路径以反斜杠结尾，保存后下一行配置读不到了。",
    ),
    "empty": (
        "Reading a defined empty value from the command line fails as if the key were missing. "
        "An inline comment after the assignment is treated as the value.",
        "命令行读取空字符串时误报键不存在，赋值后有空格的行内注释也会变成值。",
    ),
}
EXPECTED = {
    "paths": ("src/dotenv/main.py", "src/dotenv/parser.py"),
    "empty": ("src/dotenv/cli.py", "src/dotenv/parser.py"),
}


def local_view(repo, cfg, arm, text, **options):
    payload = dict(task=text, details=True, max_bytes=LIMIT[arm], **options)
    proc = subprocess.run(
        [sys.executable, "-IB", "-m", "cairn.history_index.terms", "--config", cfg],
        cwd=repo,
        input=json.dumps(payload).encode(),
        capture_output=True,
        check=True,
        timeout=30,
    )
    view = json.loads(proc.stdout)
    assert len(proc.stdout.rstrip()) <= LIMIT[arm] and view["ranking"] == "LOCAL_BM25"
    assert not proc.stderr
    request = expand(Recall.model_validate(payload))
    # Compare the entire bounded view with the installed CLI running those explicit intents.
    expected = inspect(
        repo, cfg, arm, text, full=True, **(options | {"intents": request.intents})
    )
    assert bool(view == expected)
    return view


def assisted_query(repo, cfg, text):
    view = local_view(repo, cfg, "G", text)
    return [e["title"] for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]


def inspect(repo, cfg, arm, task, *, full=False, **options):
    result = cli(
        repo,
        cfg,
        "dsh-recall",
        "--retrieval",
        "lexical",
        "--host-json",
        payload=dict(task=task, details=True, max_bytes=LIMIT[arm], **options),
    )
    view = result["display"]
    assert view["ranking"] == "LOCAL_BM25" and result["retrieval"]["ordering"] == "NONE"
    assert (
        len(json.dumps(view, ensure_ascii=False, separators=(",", ":")).encode()) <= LIMIT[arm]
    )
    assert result["memory"]["head"] == git(repo, "rev-parse", "HEAD").decode().strip()
    assert len(view.get("minimum", [])) == len(options.get("minimum", []))
    facts = [e["title"] for e in view["evidence"] if e["kind"] == "IMPLEMENTATION_FACT"]
    assert all((repo / f).is_file() for f in facts)
    return view if full else facts


def rank(facts, path):
    return facts.index(path) + 1 if path in facts else 0


def test_continuation(tmp_path):
    repo, cfg = tmp_path / "sql", tmp_path / "cfg"
    create(repo, selected(INPUT / "sqlite", "sqlite"))
    bind(tmp_path, repo, cfg, "continuation")
    for stage in range(1, 5):
        case = public_case(stage)
        (repo / TEST).parent.mkdir(exist_ok=True)
        (repo / TEST).write_bytes(case)
        commit(repo, "Public check for round " + str(stage))
        if stage > 1:
            # Only the previous stage can supply a path. Do not inspect any upcoming answer.
            (path,) = git(repo, "diff", "--name-only", "HEAD~2", "HEAD~1").decode().splitlines()
            assert path == workflow.PATH and (repo / path).is_file()
            snapshot = index(repo, cfg, "sqlite_utils")
            task = workflow.TASKS[stage - 1]
            for arm in LIMIT:
                context = {"minimum": [target_for(case)]} if arm == "B" else {}
                views = {
                    "plain": inspect(repo, cfg, arm, task, **context),
                    "scope": inspect(repo, cfg, arm, task, scope={"paths": [path]}, **context),
                    "path": inspect(
                        repo, cfg, arm, task + "\nPrevious change in " + path, **context
                    ),
                }
                print(
                    "SOURCES",
                    "continuation",
                    stage,
                    arm,
                    *(f"{k}={rank(v, path)}/{len(v)}" for k, v in views.items()),
                    flush=True,
                )
            assert (
                cli(repo, cfg, "status")["committed_memory_revision"]
                == snapshot["memory_revision"]
            )
        (repo / workflow.PATH).write_bytes(workflow.solution(stage))
        commit(repo, workflow.TASKS[stage - 1])


def test_symptoms_and_terms(tmp_path):
    repo, cfg = tmp_path / "dotenv", tmp_path / "cfg"
    create(repo, selected(INPUT / "dotenv", "dotenv"))
    bind(tmp_path, repo, cfg, "symptoms")
    before = index(repo, cfg)
    for key, (en, zh) in SYMPTOMS.items():
        for mode, query in (("en", en), ("zh", zh), ("terms", QUERIES[key])):
            facts = inspect(repo, cfg, "G", query)
            print(
                "SOURCES",
                key,
                mode,
                *(rank(facts, path) for path in EXPECTED[key]),
                "of",
                len(facts),
                flush=True,
            )
    assert cli(repo, cfg, "status")["committed_memory_revision"] == before["memory_revision"]


def test_local_terms(tmp_path):
    assert aliases("CLI for a new file") == ""
    assert aliases("命令行空字符串 空字符串") == "cli empty string"
    assert aliases("禁止透露私有数据") == ""
    for project, source in (("dotenv", "src"), ("sqlite", "sqlite_utils")):
        repo, cfg = tmp_path / project, tmp_path / ("cfg" + project)
        create(repo, selected(INPUT / project, project))
        bind(tmp_path, repo, cfg, "terms" + project)
        original = index(repo, cfg, source)
        if project == "dotenv":
            cases = [
                (
                    key,
                    SYMPTOMS[key][1],
                    "dotenv set" if key == "paths" else "dotenv get",
                    EXPECTED[key],
                )
                for key in ("paths", "empty")
            ]
        else:
            cases = [
                (
                    "add",
                    "在数据库表格添加一列，原记录保持不变。",
                    "sqlite-utils add-column",
                    ("sqlite_utils/cli.py", "sqlite_utils/db.py"),
                ),
                (
                    "insert",
                    "命令行插入多行记录时允许指定主键。",
                    "sqlite-utils insert",
                    ("sqlite_utils/cli.py", "sqlite_utils/db.py"),
                ),
                (
                    "update",
                    "按主键更新数据库中的已有记录。",
                    "sqlite-utils upsert",
                    ("sqlite_utils/cli.py", "sqlite_utils/db.py"),
                ),
            ]
        for key, zh, command, targets in cases:
            for mode, facts in (
                ("raw", inspect(repo, cfg, "G", zh)),
                ("terms", assisted_query(repo, cfg, zh)),
                ("cli", inspect(repo, cfg, "G", zh + " " + command)),
                ("combined", assisted_query(repo, cfg, zh + " " + command)),
            ):
                print(
                    "SOURCES",
                    "zh",
                    key,
                    mode,
                    *(rank(facts, x) for x in targets),
                    "of",
                    len(facts),
                    flush=True,
                )
        assert (
            cli(repo, cfg, "status")["committed_memory_revision"] == original["memory_revision"]
        )


def test_aliases_stay_in_bound_scope_and_keep_mandatory_checks(tmp_path):
    repo, cfg = tmp_path / "work", tmp_path / "cfg"
    case = public_case(1)
    create(repo, selected(INPUT / "dotenv", "dotenv") | {TEST: case})
    bind(tmp_path, repo, cfg, "localized")
    commit(repo, "Add only the public binding")
    original = index(repo, cfg)
    expected = EXPECTED["empty"]
    zh = SYMPTOMS["empty"][1]
    options = dict(scope={"paths": [expected[0]]}, minimum=[target_for(case)])
    view = local_view(repo, cfg, "B", zh, **options)
    assert [e["title"] for e in view["evidence"]] == [expected[0]]
    (minimum,) = view["minimum"]
    assert (
        minimum["key"] == "must"
        and minimum["status"] == "NOT_RUN"
        and minimum["action"] == "RUN"
    )
    # Existing intents cannot be replaced by hints from Chinese text.
    explicit = local_view(
        repo, cfg, "B", zh, intents=["NonexistentOperatorIdentifier"], **options
    )
    assert not explicit["evidence"] and explicit["minimum"] == view["minimum"]
    assert not git(repo, "status", "--porcelain")
    assert cli(repo, cfg, "status")["committed_memory_revision"] == original["memory_revision"]
    # A later commit must not use the old implementation facts. A changed public test
    # also keeps its source-review status independently of lexical recall.
    with (repo / expected[0]).open("ab") as out:
        out.write(b"\n")
    with (repo / TEST).open("ab") as out:
        out.write(b"\n")
    commit(repo, "Change a source and a required check")
    now = local_view(repo, cfg, "B", zh, **options)
    assert not now["evidence"]
    assert now["minimum"][0]["action"] == "REVIEW_SOURCE"
    assert cli(repo, cfg, "status")["committed_memory_revision"] == original["memory_revision"]
    assert not git(repo, "status", "--porcelain")
