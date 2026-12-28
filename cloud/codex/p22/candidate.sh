#!/usr/bin/env bash
# A second sealed reader. No grading route, registration rewrite or provider.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    unseen-smoke|current-unseen) ;;
    *) exit 2 ;;
esac
cd /workspace/Cairn
exec env -i PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 \
    .venv/bin/python -B -m cloud.codex.p22.candidate "$1"
