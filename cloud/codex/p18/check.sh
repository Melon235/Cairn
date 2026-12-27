#!/usr/bin/env bash
# Disposable wheel tests and offline rehearsals. Only the supervisor sees Docker.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
services=(--ro-bind /var/run/docker.sock /run/docker.sock)
case "$1" in
    flow|flow-check|flow-empty|flow-web)
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        command=(cloud.codex.p18.suite supervisor "$1")
        ;;
    reference|candidate|review|compat|boundaries|flow-guard)
        inputs=/workspace/cairn-p17-input
        [[ -d $inputs && ! -L $inputs && -O $inputs && $(stat -c %a "$inputs") == 700 ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops --ro-bind "$inputs" /input)
        if [[ $1 == flow-guard ]]; then
            extra=/workspace/cairn-p18-input
            [[ -d $extra && ! -L $extra && -O $extra && $(stat -c %a "$extra") == 700 ]]
            services+=(--ro-bind "$extra" /extra)
        fi
        command=(cloud.codex.p18.suite supervisor "$1")
        ;;
    witness|recovery|controls|guard)
        services=(--unshare-net)
        command=(pytest -q --tb=short -p no:cacheprovider)
        if [[ $1 == recovery ]]; then command+=(-s); fi
        if [[ $1 == guard ]]; then
            command+=(tests/integration/p18_recovery.py::test_pre_dispatch_integrity)
        elif [[ $1 == controls ]]; then
            command+=(-p cloud.codex.p18.controls tests/integration/p17_limits.py)
        else
            command+=("tests/integration/p18_$1.py")
        fi
        ;;
    preflight|stress)
        command=(tests.integration.p18_stack supervisor "$1")
        ;;
    *) exit 2 ;;
esac
if [[ ${services[0]} == --ro-bind ]]; then [[ -S /var/run/docker.sock ]]; fi
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
case "$1" in
    witness|recovery|controls|guard|preflight|stress)
        journal=$(mktemp -d /tmp/cairn-p18.XXXXXXXXXX)
        trap 'rmdir -- "$journal"' EXIT
        services+=(--bind "$journal" /journal)
        ;;
esac
env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-ipc --unshare-pid --unshare-uts --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind "$rt/node/bin/node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${services[@]}" --ro-bind "$PWD" "$PWD" \
    --ro-bind "$host/bwrap" "$host/bwrap" --ro-bind "$host/home/.cache" "$host/home/.cache" \
    --ro-bind "$host/home/.local/share/uv/python" "$host/home/.local/share/uv/python" \
    --chdir "$PWD" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m "${command[@]}"
