#!/usr/bin/env bash
# Offline checks only. No API, no profile installation in the real HOME, no reuse of a DB.
set +x
set -euo pipefail
umask 077
bin=${1:-.venv/bin}
python_bin=$bin/python
export CAIRN_DSH_TEST_BIN=${CAIRN_DSH_TEST_BIN:-${DSH_BIN:-}}
export CAIRN_BWRAP=${CAIRN_BWRAP:-/usr/bin/bwrap}
for resource in "$CAIRN_DSH_TEST_BIN" "$CAIRN_BWRAP"; do
    if [[ "$resource" != /* || ! -x "$resource" || ! -f "$resource" ]]; then
        echo 'Provide trusted absolute paths in DSH_BIN and CAIRN_BWRAP.' >&2
        exit 1
    fi
done
unset DEEPSEEK_API_KEY DEEPSEEK_BASE_URL DSH_HOME NODE_OPTIONS CAIRN_DSN CAIRN_CONFIG
unset CAIRN_ATLAS_ROOT CAIRN_RERANK_ENV CAIRN_CALIBRATION_ORIGINAL
export PYTHONDONTWRITEBYTECODE=1
export CAIRN_TEST_REPORT=1
if [[ ! -x "$python_bin" ]]; then
    echo 'Set up the virtual environment with uv sync --frozen first.' >&2
    exit 1
fi
case "${2:-full}" in
    full) make -j1 BIN="$bin" verify-dsh-public ;;
    yard) make -j1 BIN="$bin" test-dsh-yard-transport test-dsh-yard ;;
    interface|smoke) ;; # Cloud smoke or original two probes with their shared deadline.
    rehearse|controls) test -d /run/cairn-pg ;;
    *) echo "Unknown offline suite" >&2; exit 2 ;;
esac
image=postgres:17.8-alpine
context_host=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
if [[ "$context_host" != unix://* || "${DOCKER_HOST:-$context_host}" != unix://* ]]; then
    echo "Choose a local Docker Unix socket for this test." >&2
    exit 1
fi
if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "Start local Docker and run docker pull $image before using this test." >&2
    exit 1
fi
POSTGRES_PASSWORD=$("$python_bin" -I -c 'import secrets; print(secrets.token_hex(24))')
export POSTGRES_PASSWORD
test_id=$(docker run --rm --detach --pull=never \
    --label org.cairn.test=flash-offline \
    --tmpfs /var/lib/postgresql/data --publish 127.0.0.1::5432 \
    --env POSTGRES_DB=cairn_flash --env POSTGRES_PASSWORD "$image")
# Only stop the container started by this invocation. Leave the caller's DB alone.
stop_test_database() {
    if [[ -n ${relay_pid:-} ]]; then
        kill "$relay_pid" 2>/dev/null || :
        wait "$relay_pid" 2>/dev/null || :
    fi
    docker stop --time 10 "$test_id" >/dev/null
    # --rm can complete asynchronously after stop on rootless Docker.
    for i in {1..50}; do
        remaining=$(docker ps -aq --filter "id=$test_id") || return 1
        [[ -n $remaining ]] || return 0
        sleep 0.1
    done
    echo "Disposable database removal not confirmed." >&2
    return 1
}
trap stop_test_database EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
endpoint=$(docker port "$test_id" 5432/tcp)
if [[ ! "$endpoint" =~ ^127\.0\.0\.1:[0-9]+$ ]]; then
    echo "Expected a single Docker loopback port." >&2
    exit 1
fi
# In the Cloud controller's isolated network, forward only our published
# loopback endpoint. No DSN or password is passed to either relay.
if [[ -d /run/cairn-pg ]]; then
    echo "$test_id" >/run/cairn-pg/pending
    mv /run/cairn-pg/{pending,id}
    for i in {1..100}; do [[ ! -S /run/cairn-pg/pg.sock ]] || break; sleep 0.1; done
    test -S /run/cairn-pg/pg.sock
    env -i /usr/bin/systemd-socket-activate --listen="$endpoint" \
        /usr/lib/systemd/systemd-socket-proxyd /run/cairn-pg/pg.sock &
    relay_pid=$!
fi
export CAIRN_DSN="postgresql://postgres:${POSTGRES_PASSWORD}@${endpoint}/cairn_flash"
unset POSTGRES_PASSWORD
suite=()
smoke_args=()
if [[ -d /run/cairn-pg ]]; then
    # The controller owns Docker, the relay and the report directory. Hide
    # all three from the test host. dsh masks /tmp for its bash tool, so keep
    # pytest's synthetic check executable on a separate, ephemeral mount.
    suite=("$CAIRN_BWRAP" --unshare-user --unshare-pid --die-with-parent --cap-drop ALL
           --ro-bind / / --bind /tmp /tmp --dev /dev --proc /proc
           --tmpfs /run --setenv TMPDIR /run --)
    smoke_args=(--cloud)
fi
for ((attempt=1; attempt<=60; attempt++)); do
    if docker exec "$test_id" pg_isready -q -h 127.0.0.1 -U postgres -d cairn_flash; then
        if [[ -d /run/cairn-pg || ${2:-full} == smoke ]]; then
            "${suite[@]}" "$python_bin" -IB cloud/codex/smoke.py "${smoke_args[@]}"
            if [[ ${2:-full} == smoke ]]; then exit 0; fi
        fi
        if [[ "${2:-full}" == controls ]]; then
            "${suite[@]}" "$python_bin" -B -m pytest -q tests/integration/cloud03_controls.py \
                tests/unit/test_yard_trial.py tests/unit/test_yard_diagnostics.py
            "${suite[@]}" node --test --test-reporter=tap \
                evaluation/development/flash/construction/trial/meter.test.mjs
            exit 0
        fi
        if [[ "${2:-full}" == rehearse ]]; then
            "${suite[@]}" "$python_bin" -B -m pytest -qs tests/integration/cloud03_case.py
            exit 0
        fi
        if [[ "${2:-full}" == interface ]]; then
            "${suite[@]}" "$python_bin" -B -m pytest -qs \
                tests/integration/dsh_release_case.py::test_packaged_interface_example_with_two_real_groups
            exit 0
        fi
        if [[ "${2:-full}" == yard ]]; then
            "${suite[@]}" make -j1 BIN="$bin" test-dsh-yard-host test-dsh-turn-length
            exit 0
        fi
        "${suite[@]}" "$python_bin" -B -m pytest -q tests/integration/test_mcp.py
        "${suite[@]}" make -j1 BIN="$bin" test-dsh-host test-dsh-flash test-dsh-answers test-dsh-probes \
            test-dsh-probe-limits test-dsh-first-step test-dsh-calibration test-dsh-pilot \
            test-dsh-required-reads test-dsh-product
        exit 0
    fi
    sleep 1
done
echo "The disposable test database did not become ready in time." >&2
exit 1
