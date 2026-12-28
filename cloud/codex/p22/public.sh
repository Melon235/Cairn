#!/usr/bin/env bash
# Keep the original suite and isolation. Wait only for this run's descendants.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ $# == 1 && $1 == public && -z ${GITHUB_ACTIONS:-} ]] || exit 2
cd /workspace/Cairn
exec env -i PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 \
    .venv/bin/python -IB cloud/codex/p22/reap.py public
