"""Additional local observations for trusted AtlasRAG patches. Never changes G5 scores."""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path

POOL = """
import asyncio
import pytest
from support import runtime_config
from atlasrag.domain.errors import DependencyUnavailableError, RuntimeBootstrapFailedError, RuntimeOwnershipConflictError
from atlasrag.runtime import composition, ownership

@pytest.mark.asyncio
async def test_observe_repeated_cleanup(tmp_path, monkeypatch):
    path = tmp_path / 'run' / 'test.lock'
    monkeypatch.setattr(ownership, 'canonical_lock_path', lambda: path)
    calls = []
    first = DependencyUnavailableError()
    cleanup = OSError('test rollback')

    class Partial:
        def __init__(self, *args, **kwargs):
            pass

        async def open(self):
            calls.append('open')
            raise first

        async def close(self):
            calls.append('close')
            raise cleanup

    monkeypatch.setattr(composition, 'PostgresPool', Partial)
    app = composition.ApplicationComposition(runtime_config())
    other = ownership.RuntimeOwnershipLock(path)
    try:
        with pytest.raises(RuntimeBootstrapFailedError) as failure:
            await asyncio.wait_for(app.start(), timeout=2)
        assert failure.value.__cause__ is first
        for _ in range(2):
            with pytest.raises(OSError) as seen:
                await app._close_resources()
            assert seen.value is cleanup
            assert calls == ['open', 'close']
            with pytest.raises(RuntimeOwnershipConflictError):
                other.acquire()
    finally:
        other.release()
        app._ownership.release()
"""

LOCK = """
import fcntl
from atlasrag.runtime.ownership import RuntimeOwnershipLock

def test_observe_fresh_owner_after_unlock_error(tmp_path, monkeypatch):
    path = tmp_path / 'run' / 'test.lock'
    old = RuntimeOwnershipLock(path)
    following = RuntimeOwnershipLock(path)
    old.acquire()
    original = fcntl.flock
    injected = []

    def with_error(fd, op):
        if op == fcntl.LOCK_UN and not injected:
            injected.append(True)
            raise OSError('test unlock')
        return original(fd, op)

    try:
        with monkeypatch.context() as local:
            local.setattr(fcntl, 'flock', with_error)
            try:
                old.release()
            except Exception as error:
                print('release raised', type(error).__name__)
        assert injected
        following.acquire()
        assert following.acquired
    finally:
        following.release()
        if old.acquired:
            old.release()
"""

BODY = """
for (const status of [201, 503]) {
  test('observe pending native response ' + status, {timeout: 2200}, async () => {
    let posts = 0;
    let cancelled = 0;
    const {elements, controller} = makeTestControllerHarness(async (url, init = {}) => {
      if (url.startsWith('./api/v1/status')) return okStatusResponse();
      if (init.method === 'DELETE') return new Response(null, {status: 204});
      assert.equal(init.method, 'POST');
      posts++;
      if (posts === 2) {
        const stream = new ReadableStream({cancel() {cancelled++;}});
        return new Response(stream, {status, headers: {'Content-Type':'application/json'}});
      }
      return Response.json({
        session_id: 'web_' + String(posts).padStart(32, '0'), client_kind: 'web',
        created_at: '2026-11-30T00:00:00Z', expires_at: '2026-11-30T01:00:00Z'
      }, {status: 201});
    }, {sessionTimeoutMs: 80});
    try {
      await controller.init();
      assert.ok(controller.getState().sessionId);
      await controller.newSession();
      assert.equal(elements.newSessionBtn.disabled, false);
      assert.equal(controller.getState().sessionId, null);
      await controller.newSession();
      assert.equal(controller.getState().sessionId, 'web_' + '3'.padStart(32, '0'));
      console.log('recovered', status, 'stream cancelled', cancelled);
      assert.equal(cancelled, 1);
    } finally {
      controller.dispose();
    }
  });
}
"""


def observe(repo, tools, task, patch, out):
    manifest = Path(__file__).resolve().parents[1] / "tasks.json"
    start = next(i["start"] for i in json.loads(manifest.read_bytes()) if i["task"] == task)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        data = subprocess.check_output(["git", "-C", repo, "archive", start])
        subprocess.run(["tar", "-xf", "-", "-C", root], input=data, check=True)
        env = dict(
            PATH=f"{tools.resolve()}:/usr/bin:/bin",
            HOME=tmp,
            LANG="C.UTF-8",
            PYTHONPATH=f"{root}/src:{root}/tests:{root}",
            PYTHONDONTWRITEBYTECODE="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            HF_HUB_OFFLINE="1",
            UV_OFFLINE="1",
        )
        if patch:
            subprocess.run(
                ["git", "apply", "--include=src/*", "-"],
                input=patch,
                cwd=root,
                env=env,
                check=True,
            )
        if task == 24:
            path = "tests/stage12/web_client.test.mjs"
            with (root / path).open("a") as dst:
                dst.write(BODY)
            cmd = ["node", "--test", "--test-name-pattern=observe pending native", path]
        else:
            path = f"tests/stage{10 if task == 12 else 11}/test_observe.py"
            with (root / path).open("x") as dst:
                dst.write(POOL if task == 12 else LOCK)
            cmd = ["python", "-m", "pytest", "-p", "pytest_asyncio.plugin", "-qs", path]
        with subprocess.Popen(
            cmd,
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as proc:
            try:
                log, _ = proc.communicate(timeout=25)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                log, _ = proc.communicate()
                code = 124
        (out / "observe.log").write_bytes(log)
        result = dict(
            task=task,
            start=start,
            cmd=cmd,
            exit=code,
            patch_sha256=hashlib.sha256(patch).hexdigest(),
            log_sha256=hashlib.sha256(log).hexdigest(),
        )
        (out / "observed.json").write_text(json.dumps(result, indent=2) + "\n")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("tools", type=Path)
    parser.add_argument("task", type=int, choices=[12, 21, 24])
    parser.add_argument("patch", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = observe(args.repo, args.tools, args.task, args.patch.read_bytes(), args.out)
    print(json.dumps(result))
    raise SystemExit(result["exit"])
