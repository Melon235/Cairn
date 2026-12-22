"""A live foreground reader must notice commits made by a different client."""

import os

from cairn.dsh_history import publish
from cairn.safety import canonical

from .dsh_support import refund
from .support import approve, create
from .test_dsh_reader_ipc import query, running


def test_external_rule_approval_refreshes_cached_history_and_invalidates_old_turn(
    service, repo, tmp_path
):
    refund(repo)
    facts = publish(service, "pkg", "tests", 2)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "CAIRN_DSN")}
    frame = dict(protocol=1, cwd=str(repo), retrieval="lexical")
    ask = canonical(
        dict(**frame, command="dsh-recall", input=dict(task="refund", details=True))
    )
    with running(repo, tmp_path / "cfg", "lexical", env) as (address, process):

        def recall(ordinal, reused):
            result = query(address, ask)
            assert result["ok"] and process.poll() is None
            stats = result["result"]["retrieval"]["reader"]
            assert stats["ordinal"] == ordinal and stats["history_reused"] == reused
            return result["turn"], result["result"]["memory"]

        token, before = recall(1, 0)
        assert not before["rules"] and before["revision"] == facts["memory_revision"]
        ref = before["evidence"][0]
        detail = canonical(
            dict(
                **frame,
                command="dsh-read",
                turn=token,
                input=dict(
                    revision=before["revision"],
                    snapshot=before["snapshot"],
                    id=ref["id"],
                    version=ref["version"],
                ),
            )
        )
        assert query(address, detail)["ok"]
        assert recall(2, facts["files"])[1] == before
        receipt = service.capture(create(service, key="refund-rule", title="Refund retry"))
        rule = approve(service, receipt)
        expired = query(address, detail)
        assert not expired["ok"] and expired["error"]["error_code"] == "REVISION_CONFLICT"
        _, after = recall(3, 0)
        assert after["revision"] == service.store.head() != before["revision"]
        assert after["snapshot"] == before["snapshot"]
        assert [r["id"] for r in after["rules"]] == [rule]
        assert recall(4, facts["files"])[1] == after
