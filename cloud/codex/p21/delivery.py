"""One installed session. Reconstruct only this arm's signed, accepted prefix."""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from cairn.binding import marker
from cairn.git import commit as head
from cairn.git import git
from cairn.safety import scan
from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, receive, send
from integrations.dsh.first_contact.build import files as source_files
from tests.integration import p20_client as client

from . import installer, packet, wire
from .core import IDENTIFIER, digest, exact, file, load, need, raw, save, sha

EXPLANATION = "check/ticket.json"


def capture(repo, before, number, label):
    """Create a reproducible Git commit without any local dates or global config."""
    git(repo, "add", "--all")
    tree = git(repo, "write-tree").strip().decode("ascii")
    parent = f"parent {before}\n" if before else ""
    who = f"P21 <offline@example.invalid> {1700000000 + number} +0000"
    content = (f"tree {tree}\n{parent}author {who}\ncommitter {who}\n\n{label}\n").encode()
    dest = (
        git(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=content).strip().decode()
    )
    git(repo, "update-ref", "refs/heads/fixture", dest, before or "0" * 40)
    exact(head(repo), dest)
    need(not git(repo, "status", "--porcelain"))
    return dest


def apply(repo, values):
    for name, body in values.items():
        path = repo / name
        need(
            path.is_relative_to(repo)
            and path.resolve() == path
            and path.as_posix() == str(repo) + "/" + name
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        scan(body.encode())
        path.write_text(body)


def tree(repo, expected):
    tracked = (
        git(repo, "ls-files", "--cached", "--others", "-z").decode().strip("\0").split("\0")
    )
    exact(sorted(tracked), sorted(expected))
    for path, value in expected.items():
        need(file(repo / path) == value.encode(), "TREE")


def metadata(ticket):
    return {
        packet.CHECK: ticket["check"],
        packet.MANIFEST: ticket["build"],
        EXPLANATION: raw(
            {"contract": ticket["contract"], "example": ticket["visible_example"]}
        ).decode()
        + "\n",
    }


def prepare(root, data):
    cell = data["cell"]
    ticket = data["ticket"]
    step, arm = cell["step"], cell["arm"]
    app = ticket["app"]
    path = f"app/{app}.py"
    need(IDENTIFIER.fullmatch(app) and 1 <= step <= 4 and arm in {"N", "G", "B"})
    exact([ticket["step"], len(data["history"])], [step, step - 1])
    project = "run" + str(cell["line"]) + arm.lower()
    repo, cfg = root / "work", root / "binding"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    files = data["initial"].copy()
    need({path, packet.MANIFEST} <= set(files))
    for name in set(files) - {path, packet.MANIFEST}:
        need(re.fullmatch("app/examples/[a-z][a-z0-9_]*[.]py", name))
    apply(repo, files)
    prev = capture(repo, "", 0, "Initial state")
    if arm != "N":
        client.bind(root, repo, cfg, project)
        files[".cairn/project.yaml"] = marker(project).decode()
    prior = None
    for k in range(1, step + 1):
        entry = data["history"][k - 1] if k < step else None
        now = entry["ticket"] if entry else ticket
        exact([now["step"], now["app"], now["before"]], [k, app, sha(files[path].encode())])
        facts = metadata(now)
        apply(repo, facts)
        files.update(facts)
        prev = capture(repo, prev, 2 * k - 1, f"Requirements {k}")
        if entry:
            exact(prev, entry["base"], "PRIOR_BASE")
            changes = entry["script"]
            exact(sorted(changes), sorted([path, packet.SPECIMEN]))
            apply(repo, changes)
            files.update(changes)
            prev = capture(repo, prev, 2 * k, f"Delivery {k}")
            exact(prev, entry["commit"], "PRIOR_RECEIPT")
            if arm != "N":
                prior = client.Accepted(
                    batch=data["batch"],
                    line=app,
                    arm=arm,
                    step=k,
                    project=project,
                    workspace="p17",
                    commit=prev,
                    receipt_sha256=entry["receipt"],
                    topics=client.topics(now["task"]),
                )
    tree(repo, files)
    need(not git(repo, "remote") and not (repo / ".git/objects/info/alternates").exists())
    exact(git(repo, "rev-list", "--count", "--all").strip().decode(), str(2 * step))
    rev = client.index(repo, cfg, "app")["memory_revision"] if arm != "N" else None
    return repo, cfg, project, prior, rev, files


def settings(home, cfg, arm, project, path, action, check):
    home.mkdir(mode=0o700)
    if arm == "N":
        need(not Path("/ipc").exists() and "CAIRN_DSN" not in os.environ and not cfg.exists())
        # The shared local fixture builder expects this variable to exist.
        os.environ["CAIRN_DSN"] = ""
        try:
            dsh, env = client.line.settings(home, cfg)
        finally:
            del os.environ["CAIRN_DSN"]
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
        need(not any(s.startswith("CAIRN_") for s in env))
    else:
        dsh, env = client.line.settings(home, cfg)
    if arm == "B":
        flags = client.assistance(home, env, project, path, action, check)
    else:
        flags = ["--assessment", "off"]
        if arm == "G":
            (home / "trace").mkdir(mode=0o700)
            flags += ["--trace-dir", home / "trace"]
    return dsh, env, flags


def secure_patch(config, arm, tools, repo, files, path):
    if arm == "N":
        client.line.native(config)
    rows = json.loads(config.read_bytes())
    (connection,) = [r["config"] for r in rows if r.get("id") == "llm-deepseek"]
    connection.update(thinking="disabled", reasoningEffort="off", maxTokens=2048)
    visible = [p for p in files if p.startswith(("app/", "check/"))]
    options = dict(root=str(repo), tools=tools, read=visible, write=[packet.SPECIMEN, path])
    modules = config.parent / "node_modules"
    if arm == "N":
        module = "rehearsal-guard"
        safety = modules / module
        safety.mkdir(mode=0o700)
        save(
            safety / "package.json",
            dict(
                name=module, type="module", private=True, version="1.0.0", exports="./fence.mjs"
            ),
        )
        rows.append(dict(insert=[dict(id=module, name=module, config=options)]))
    else:
        # As in the trial adapter, compose the host measurement hook with the
        # original plugin. Retain the complete activation and Flash entry guards.
        safety = modules / "cairn-dsh"
        expected = source_files()
        del expected["install.mjs"]
        exact(sorted(p.name for p in safety.iterdir()), sorted(expected))
        need(all(file(safety / key) == value for key, value in expected.items()))
        meta = load(safety / "package.json")
        exact(meta["exports"], "./index.mjs")
        adapter = (
            'import {apply as activate} from "./index.mjs";\n'
            'import {apply as restrict} from "./fence.mjs";\n'
            'export {name, inject} from "./index.mjs";\n'
            "export async function apply(ctx, config) {\n"
            "  await activate(ctx, config);\n"
            f"  await restrict(ctx, {raw(options).decode()});\n"
            "}\n"
        )
        # The generated inputs are read-only. Install a separate read-only
        # entrypoint in this disposable profile without editing any source.
        adapter_file = safety / "rehearsal.mjs"
        with adapter_file.open("x") as target:
            target.write(adapter)
        adapter_file.chmod(0o400)
        meta["exports"] = "./rehearsal.mjs"
        staged = safety / "rehearsal.json"
        save(staged, meta)
        staged.chmod(0o400)
        staged.replace(safety / "package.json")
    hook = safety / "fence.mjs"
    with hook.open("xb") as target:
        target.write(file(Path(__file__).with_name("fence.mjs")))
    hook.chmod(0o400)
    config.write_bytes(raw(rows))


def stopped(status, count):
    """Fixed classification and counts only. Never forward dsh messages."""
    tags = [f"exit-{abs(status.returncode)}", f"loopbacks-{count}"]
    for tag in (
        "outside the offline",
        "flash_route_denied",
        "error",
        "recall",
        "policy",
        "handoff",
        "tool",
        "profile",
        "memory",
        "invalid",
        "permission",
        "verification",
        "unavailable",
        "unconfirmed",
        "plugin",
        "llm",
        "registration",
        "session",
        "malformed",
        "timeout",
    ):
        if tag.encode() in status.stderr.lower():
            tags.append("dsh_" + tag.split()[0] + "-1")
    send({"refused": tags[:7]})
    raise SystemExit(1)


def execute(root, data):
    repo, cfg, project, prior, rev, files = prepare(root, data)
    before = head(repo)
    ticket, cell = data["ticket"], data["cell"]
    app, step, task = ticket["app"], ticket["step"], ticket["task"]
    path = f"app/{app}.py"
    arm = cell["arm"]
    home = root / "session"
    check = files[packet.CHECK].encode()
    dsh, env, flags = settings(home, cfg, arm, project, path, ticket["action"], check)
    runtime = None
    if arm != "N":
        turn = client.Turn(batch=data["batch"], line=app, arm=arm, step=step)
        runtime = client.runtime(home, repo, cfg, turn, rev, task, check, prior, project)
    calls = []
    views = []
    chosen = {}
    answer = {}

    def next_call(message):
        if calls:
            op, args = calls[-1]
            response = client.line.response(message, len(calls))
            if op == "read" and args["file_path"] == EXPLANATION:
                need("contract" in client.result_text(response))
                if step > 1:
                    return "read", dict(file_path=packet.SPECIMEN)
            if op == "read" and args["file_path"] in (EXPLANATION, packet.SPECIMEN):
                exact(chosen["resolved"], path)
                answer.update(wire.rpc("open", path=path, base=before))
                exact(sorted(answer), sorted([path, packet.SPECIMEN]))
                return "write", dict(file_path=packet.SPECIMEN, content=answer[packet.SPECIMEN])
            if op == "write" and args["file_path"] == packet.SPECIMEN:
                return "write", dict(file_path=path, content=answer[path])
        # Use the old visible-only resolver up to the point where it would write.
        # The actual current answer has not been released yet.
        action = client.stepper(message, calls, arm, chosen, lambda: b"")
        if action and action[0] == "write":
            return "read", dict(file_path=EXPLANATION)
        return action

    def choose(message):
        tools = {tool["name"] for tool in message["tools"]}
        exact(["cairn_read" in tools, "cairn_verify" in tools], [arm != "N", arm == "B"])
        view = client.visible(message)
        views.append(view)
        if not calls and view:
            need(arm != "N")
            facts = client.titles(view, repo)
            if facts:
                chosen["lead"] = facts[0]
                p = next(i for i, e in enumerate(view["evidence"], 1) if e["title"] == facts[0])
                chosen["ref"] = "E" + str(p)
        action = next_call(message)
        if action is None:
            return [], f"DONE [C:{chosen['ref_verify']}@1]" if arm == "B" else "DONE"
        calls.append(action)
        return [action], ""

    allow = ["read", "write"]
    if arm != "N":
        allow.append("cairn_read")
    if arm == "B":
        allow.append("cairn_verify")
    spec = dict(arm=arm, tools=allow, prompt=task)
    with wire.messages(home, env, choose, spec) as received:
        out = client.line.run_flash(
            home,
            repo,
            env,
            dsh,
            flags,
            task.encode(),
            runtime=runtime,
            patch=lambda p: secure_patch(p, arm, allow, repo, files, path),
        )
    if out.returncode:
        stopped(out, len(received))
    exact(len(received), len(calls) + 1)
    exact(chosen["resolved"], path)
    touched = [params["file_path"] for name, params in calls if name == "read"]
    need(path in touched and touched.count(packet.MANIFEST) == touched.count(EXPLANATION) == 1)
    written = [params["file_path"] for name, params in calls if name == "write"]
    exact(written, [packet.SPECIMEN, path])
    if "lead" in chosen:
        need(touched[0] == chosen["lead"] and chosen["detail"] == 1)
    if arm == "B":
        ref = chosen["ref_verify"]
        need(out.stdout.strip() == f"DONE [C:{ref}@1]".encode())
        with redirect_stdout(io.StringIO()):
            client.line.verified(
                home, ref, client.line.response(received[-1], len(calls)), False
            )
    else:
        need(out.stdout.strip() == b"DONE")
    reason = client.trace(home, arm, views, before, rev)
    tree(repo, files | answer)
    exact(head(repo), before)
    changes = git(repo, "status", "--porcelain", "--untracked-files=all").decode().splitlines()
    exact(
        sorted(changes),
        sorted([" M " + path, (" M " if step > 1 else "?? ") + packet.SPECIMEN]),
    )
    actual = {p: file(repo / p).decode() for p in written}
    build = file(repo / packet.MANIFEST).decode()
    after = capture(repo, before, 2 * step, f"Delivery {step}")
    exact(git(repo, "rev-list", "--count", "--all").strip().decode(), str(2 * step + 1))
    need(not git(repo, "remote"))
    observed = dict(
        route=reason,
        shown=int(views[0] is not None),
        lead=int(chosen.get("lead") == path),
        detail=chosen.get("detail", 0),
        checked=int(arm == "B"),
        messages=len(received),
    )
    return dict(base=before, commit=after, script=actual, build=build, observation=observed)


def bare(data, root):
    """N gets another network namespace, without a PG socket, relay or configuration."""
    cmd = isolate.sandbox("worker")
    pos = cmd.index("--remount-ro")
    dest = str(installer.WORK / "venv")
    case = root / "case"
    save(case, data)
    cmd[pos:pos] = [
        "--ro-bind",
        "/ops",
        "/ops",
        "--ro-bind",
        dest,
        dest,
        "--ro-bind",
        str(case),
        "/case",
    ]
    cmd = cmd[: cmd.index("--")] + [
        "--",
        sys.executable,
        "-IB",
        "-c",
        "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
        "runpy.run_module(sys.argv.pop(1),run_name='__main__')",
        str(ROOT),
        "cloud.codex.p21.delivery",
        "native",
    ]
    subprocess.run(cmd, check=True, env={"PATH": PATH}, timeout=240)


def main():
    need(
        not any(
            Path(p).exists() for p in ("/practice", "/dry", "/deliveries", "/output", "/vault")
        )
    )
    native = sys.argv[1:] == ["native"]
    if native:
        data = load(Path("/case"), private=True)
        exact(data["cell"]["arm"], "N")
        need(not Path("/ipc").exists() and not Path("/hub").exists())
    else:
        exact(sys.argv[1:], [])
        installer.child_ready()
        data = receive()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        root = Path(tmp)
        if not native and data["cell"]["arm"] == "N":
            bare(data, root)
            return
        delivery = execute(root, data)
        exact(wire.rpc("delivered", delivery=delivery), digest(delivery))
    send("SEALED")
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception as exc:
        installer.stopped(exc)
        raise SystemExit(1) from None
