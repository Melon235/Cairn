#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && $1 == check && -z ${GITHUB_ACTIONS:-} ]]
exec env -i PATH=/usr/local/bin:/usr/bin:/bin .venv/bin/python -B -m cloud.codex.p23.ready check
