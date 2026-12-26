#!/usr/bin/env bash
# This outer mount only supplies the pinned node to the trusted reviewer.
# dsh and the grader get separate allowlisted, disconnected mounts in isolate.py.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ -z ${GITHUB_ACTIONS:-} ]]
case "${1:-}" in
    --execute) ;;
    --verify|--regrade|--recount|--status) unset DEEPSEEK_API_KEY ;;
    *) exit 2 ;;
esac
unset OPENAI_API_KEY DEEPSEEK_BASE_URL CAIRN_DSN CAIRN_CONFIG DSH_HOME NODE_OPTIONS NODE_PATH \
      YARD_SPEC CAIRN_REQUEST_SPEC CAIRN_SYNTHETIC_SPEC PYTHONPATH PYTHONHOME PYTHONOPTIMIZE SSLKEYLOGFILE
node=/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node
state=/workspace/.cairn-p15-private
[[ -x $node && -d $state && ! -L $state ]]
exec /usr/bin/bwrap --unshare-user --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp \
    --bind "$state" "$state" --bind "$PWD/.git" "$PWD/.git" \
    --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --setenv PATH /usr/local/bin:/usr/bin:/bin -- \
    .venv/bin/python -IB cloud/codex/p15b/entry.py "$@"
