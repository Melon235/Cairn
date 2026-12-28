#!/usr/bin/env bash
# Historical sources run only in a private, read-only mount namespace.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    a|b|c|d|e|t|fa|fb|fc|fd|g|h|ia|ib|ic|id|ih|ig) ;;
    *) exit 2 ;;
esac
cd /workspace/Cairn
env -i PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 .venv/bin/python -B -m cloud.codex.p22.archive "$1"
