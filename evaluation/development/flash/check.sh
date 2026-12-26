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
    interface) ;; # Run the original two probes with their shared deadline.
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
    docker stop --time 10 "$test_id" >/dev/null
}
trap stop_test_database EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
endpoint=$(docker port "$test_id" 5432/tcp)
if [[ ! "$endpoint" =~ ^127\.0\.0\.1:[0-9]+$ ]]; then
    echo "Expected a single Docker loopback port." >&2
    exit 1
fi
export CAIRN_DSN="postgresql://postgres:${POSTGRES_PASSWORD}@${endpoint}/cairn_flash"
unset POSTGRES_PASSWORD
for ((attempt=1; attempt<=60; attempt++)); do
    if docker exec "$test_id" pg_isready -q -h 127.0.0.1 -U postgres -d cairn_flash; then
        if [[ "${2:-full}" == interface ]]; then
            "$python_bin" -B -m pytest -qs \
                tests/integration/dsh_release_case.py::test_packaged_interface_example_with_two_real_groups
            exit 0
        fi
        if [[ "${2:-full}" == yard ]]; then
            make -j1 BIN="$bin" test-dsh-yard-host test-dsh-turn-length
            exit 0
        fi
        "$python_bin" -B -m pytest -q tests/integration/test_mcp.py
        make -j1 BIN="$bin" test-dsh-host test-dsh-flash test-dsh-answers test-dsh-probes \
            test-dsh-probe-limits test-dsh-first-step test-dsh-calibration test-dsh-pilot \
            test-dsh-required-reads test-dsh-product
        exit 0
    fi
    sleep 1
done
echo "The disposable test database did not become ready in time." >&2
exit 1
