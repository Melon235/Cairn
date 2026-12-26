#!/usr/bin/env bash
# Two disconnected views. The fixture process cannot see the frozen ledger.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
mounts=()
case "$1" in
    inspect)
        old=/workspace/.cairn-p15-private
        [[ -d $old/batch && -f $old/started && -f $old/lock ]] || {
            echo 'UNVERIFIED missing frozen evidence' >&2
            exit 1
        }
        mounts=(--perms 0700 --dir "$old")
        for name in batch started lock; do
            [[ ! -L "$old" && ! -L "$old/$name" ]]
            mounts+=(--ro-bind "$old/$name" "$old/$name")
        done
        command=(-m cloud.codex.p16.incident)
        ;;
    test)
        command=(-m pytest -q -p no:cacheprovider --tb=short tests/integration/p16_case.py
                 tests/integration/p16_limits.py)
        ;;
    *) exit 2 ;;
esac
node=/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node
exec env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-net --unshare-ipc --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --tmpfs /home --tmpfs /run \
    --tmpfs /workspace --ro-bind "$PWD" "$PWD" --ro-bind /workspace/.cairn-p1 /workspace/.cairn-p1 \
    "${mounts[@]}" --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --chdir "$PWD" --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    --setenv CAIRN_BWRAP /workspace/.cairn-p1/bwrap -- .venv/bin/python -B "${command[@]}"
