#!/usr/bin/env bash
# Only the local database supervisor sees Docker. All test traffic stays in new netns.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 0 && -z ${GITHUB_ACTIONS:-} && -S /var/run/docker.sock ]]
node=/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node
exec env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-ipc --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --tmpfs /home --tmpfs /run \
    --ro-bind /var/run/docker.sock /run/docker.sock --tmpfs /workspace \
    --ro-bind "$PWD" "$PWD" --ro-bind /workspace/.cairn-p1 /workspace/.cairn-p1 \
    --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --chdir "$PWD" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m tests.integration.p16_stack supervisor
