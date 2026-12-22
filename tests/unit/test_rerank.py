"""Only local transport doubles. Network acceptance has its own opt-in target."""

import json
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing

import pytest

from cairn import rerank, rerank_http
from cairn.rerank import Gateway, Grant
from cairn.safety import sha


def configure(path, **changes):
    values = dict(
        **rerank._TARGET,
        API_KEY="not-a-credential",
        ALLOW_REMOTE="1",
        MAX_HTTP_ATTEMPTS="2",
        TIMEOUT_SECONDS="30",
        DATA_SCOPE="shop/dev",
        MAX_REQUESTS="3",
        MAX_COST_USD="0.1",
    )
    values.update(changes)
    path.write_text("".join(f"CAIRN_RERANK_{k}={v}\n" for k, v in values.items()))
    path.chmod(0o600)


def body(query="replay", text="approved"):
    return json.dumps(
        {
            "messages": [
                {"role": "system", "content": "rank"},
                {
                    "role": "user",
                    "content": json.dumps(
                        {"task": query, "candidates": [{"id": "p1", "text": text}]}
                    ),
                },
            ],
            "model": "deepseek-flash",
            "max_tokens": 256,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "stream": False,
        }
    ).encode()


@pytest.fixture
def grant(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    path = tmp_path / "rerank.env"
    configure(path)
    monkeypatch.setenv("CAIRN_RERANK_ENV", str(path))

    def unexpected(*args):
        pytest.fail("an offline policy test must not issue a network request")

    monkeypatch.setattr(rerank, "_post", unexpected)
    return path


def route(query="replay", text="approved", current=True):
    return Gateway.for_request(
        "shop/dev", query, frozenset([sha(text.encode())]), lambda: current
    )


@pytest.mark.parametrize(
    "changes",
    [
        dict(ALLOW_REMOTE="0"),
        dict(DATA_SCOPE="shop/other"),
        dict(DATA_SCOPE="other/dev"),
        dict(DATA_SCOPE="shop/*"),
        dict(DATA_SCOPE="none"),
        dict(API_KEY=""),
        dict(MODEL="different"),
        dict(THINKING="enabled"),
        dict(PROVIDER="other"),
        dict(BASE_URL="https://example.invalid"),
        dict(MAX_HTTP_ATTEMPTS="3"),
        dict(SDK_MAX_RETRIES="1"),
        dict(MAX_COST_USD="NaN"),
        dict(MAX_REQUESTS="0"),
        dict(MAX_COST_USD="0"),
        dict(TIMEOUT_SECONDS="0"),
        dict(EXTRA="1"),
    ],
)
def test_bad_settings_are_not_permission(grant, changes):
    configure(grant, **changes)
    assert route().exchange(body()) == b"POLICY"


def test_unsafe_files_stale_grant_and_missing_opt_in(grant, monkeypatch):
    first = route()
    assert "not-a-credential" not in repr(first)
    configure(grant, ALLOW_REMOTE="0")
    assert first.exchange(body()) == b"POLICY"
    configure(grant)
    grant.chmod(0o644)
    assert route().grant is None
    grant.chmod(0o600)
    alt = grant.with_suffix(".old")
    grant.rename(alt)
    grant.symlink_to(alt)
    assert route().grant is None
    grant.unlink()
    configure(grant, API_KEY="", KEY_FILE=str(alt))
    assert route().grant is not None
    alt.chmod(0o640)
    assert route().grant is None
    monkeypatch.delenv("CAIRN_RERANK_ENV")
    assert route() is None


def test_minimal_payload_scope_and_secret_rejection(grant):
    assert route(current=False).exchange(body()) == b"POLICY"
    assert route().exchange(body(query="changed")) == b"POLICY"
    assert route().exchange(body(text="not approved")) == b"POLICY"
    for value in ["api_key=" + "sample-only", "not-a-credential", "Bearer " + "x" * 24]:
        assert route(query=value).exchange(body(query=value)) == b"POLICY"
        assert route(text=value).exchange(body(text=value)) == b"POLICY"
    for extra in [
        {"tools": []},
        {"max_tokens": 300},
        {"stream": True},
        {"model": "unexpected"},
    ]:
        assert (
            route().exchange(json.dumps(dict(json.loads(body()), **extra)).encode())
            == b"POLICY"
        )
    assert not route().grant.ledger.exists()


def test_budget_reopen_concurrent_and_cost_floor(grant):
    policy = Grant.load(grant, "shop/dev")
    # Separate processes must not all observe the same remaining capacity.
    with ProcessPoolExecutor(max_workers=4) as processes:
        tickets = [processes.submit(policy.reserve) for _ in range(10)]
        assert sorted([n for f in tickets if (n := f.result()) is not None]) == [1, 2, 3]
    assert route().exchange(body()) == b"BUDGET"
    assert policy.ledger.stat().st_mode & 0o777 == 0o600
    configure(grant, MAX_REQUESTS=8, MAX_COST_USD="0.04")
    assert route().exchange(body()) == b"BUDGET"
    assert Grant.load(grant, "shop/dev").reserve() is None


def test_timeout_charges_even_without_a_response(grant, monkeypatch):
    def timeout(*args):
        raise TimeoutError

    monkeypatch.setattr(rerank, "_post", timeout)
    configure(grant, MAX_REQUESTS="1")
    gateway = route()
    assert gateway.exchange(body()) == b"TIMEOUT"
    assert route().exchange(body()) == b"BUDGET"
    with closing(sqlite3.connect(gateway.grant.ledger)) as conn:
        assert conn.execute("select reserved,result,input_tokens from attempts").fetchall() == [
            (rerank.RESERVE, "TIMEOUT", None)
        ]


def test_no_redirect_and_server_certificate_required(grant, monkeypatch):
    attempts = []

    class Client:
        def __init__(self, host, timeout, context):
            assert host == "api.deepseek.com" and timeout == 30
            assert (
                context.check_hostname and context.verify_mode == rerank_http.ssl.CERT_REQUIRED
            )

        def request(self, method, path, data, headers):
            assert method == "POST" and path == "/chat/completions" and data == body()
            attempts.append(True)

        def getresponse(self):
            return type("Reply", (), dict(status=302))()

        def close(self):
            pass

    monkeypatch.setattr(rerank_http.http.client, "HTTPSConnection", Client)
    policy = Grant.load(grant, "shop/dev")
    assert rerank_http.post(policy.key, policy.timeout, body()) == ("HTTP", b"")
    assert attempts == [True]


def test_gateway_counts_late_responses_and_policy_does_not_change_behavior(grant, monkeypatch):
    gateway = route()
    configure(grant, ALLOW_REMOTE="0")
    assert route().limits == gateway.limits and route().grant is None
    configure(grant)
    counts = iter([(157, 15), (178, 15)])

    def late(policy, data):
        prompt, completion = next(counts)
        return "OK", json.dumps(
            {
                "usage": {
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "total_tokens": prompt + completion,
                }
            }
        ).encode()

    monkeypatch.setattr(rerank, "_post", late)
    assert gateway.exchange(body()).startswith(b"OK ")
    assert gateway.exchange(body()).startswith(b"OK ")
    assert gateway.totals() == dict(
        attempts=2, prompt_tokens=335, completion_tokens=30, missing_usage=0
    )


def test_duplicate_fields_and_over_limit_receipt_block_requests(grant, monkeypatch):
    gateway = route()
    assert gateway.exchange(b'{"tools": [], "tools": []} ') == b"POLICY"

    def oversize(policy, data):
        return (
            "OK",
            b'{"usage":{"prompt_tokens":36000,"completion_tokens":8,"total_tokens":36008}}',
        )

    monkeypatch.setattr(rerank, "_post", oversize)
    gateway.exchange(body())
    assert gateway.totals()["missing_usage"] == 1
    assert route().exchange(body()) == b"BUDGET"


@pytest.mark.parametrize("total", [None, 21, True])
def test_unconfirmed_usage_is_not_charged_as_observed_tokens(grant, monkeypatch, total):
    usage = dict(prompt_tokens=15, completion_tokens=5)
    if total is not None:
        usage["total_tokens"] = total
    monkeypatch.setattr(
        rerank, "_post", lambda *_: ("OK", json.dumps(dict(usage=usage)).encode())
    )
    gateway = route()
    gateway.exchange(body())
    assert gateway.totals() == dict(
        attempts=1, prompt_tokens=0, completion_tokens=0, missing_usage=1
    )
    with closing(sqlite3.connect(gateway.grant.ledger)) as conn:
        assert conn.execute("select reserved,result from attempts").fetchone() == (
            rerank.RESERVE,
            "UNKNOWN",
        )
