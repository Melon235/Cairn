#!/usr/bin/env bash
# Opt-in, local Docker only. Keep the example database out of existing deployments.
set +x
set -euo pipefail

python_bin=${1:-.venv/bin/python}
if [[ ! -x "$python_bin" ]]; then
    echo 'Set up the virtual environment with uv sync --frozen first.' >&2
    exit 1
fi
image=postgres:17.8-alpine
context_host=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
if [[ "$context_host" != unix://* || "${DOCKER_HOST:-$context_host}" != unix://* ]]; then
    echo "Choose a local Docker Unix socket for the demo." >&2
    exit 1
fi
if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "Start local Docker and run docker pull $image before using this demo." >&2
    exit 1
fi
POSTGRES_PASSWORD=$("$python_bin" -I -c 'import secrets; print(secrets.token_hex(24))')
export POSTGRES_PASSWORD
demo_id=$(docker run --rm --detach --pull=never \
    --tmpfs /var/lib/postgresql/data --publish 127.0.0.1::5432 \
    --env POSTGRES_DB=cairn_demo --env POSTGRES_PASSWORD "$image")
# Only stop the container started by this invocation. Leave the caller's DB alone.
stop_demo_database() {
    docker stop --time 10 "$demo_id" >/dev/null
}
trap stop_demo_database EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
endpoint=$(docker port "$demo_id" 5432/tcp)
if [[ ! "$endpoint" =~ ^127\.0\.0\.1:[0-9]+$ ]]; then
    echo "Expected a single Docker loopback port." >&2
    exit 1
fi
export CAIRN_DSN="postgresql://postgres:${POSTGRES_PASSWORD}@${endpoint}/cairn_demo"
unset POSTGRES_PASSWORD
for ((attempt=1; attempt<=60; attempt++)); do
    if docker exec "$demo_id" pg_isready -q -h 127.0.0.1 -U postgres -d cairn_demo; then
        "$python_bin" -I examples/import_demo/run.py
        exit 0
    fi
    sleep 1
done
echo "The demonstration database did not become ready in time." >&2
exit 1
