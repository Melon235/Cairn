#!/usr/bin/env bash
# Each counter has a different disposable directory. No client or database is started.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P23
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
add() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
launch=(.venv/bin/python -B -m cloud.codex.p23.supervise)
base=$base/D/faults
module=interrupt
if [[ $1 == audit ]]; then
    add "$base" /readback
    todo=(audit)
else
    [[ $1 == exercise ]]
    mkdir -m 700 "$base" "$base/logs"
    add "$base/logs" /out --bind
    todo=(claimed response delivered signed duplicate tamper control)
fi
initial=("${mounts[@]}")
for operation in "${todo[@]}"; do
    mounts=("${initial[@]}")
    if [[ $operation != audit ]]; then
        mkdir -m 700 "$base/$operation"
        add "$base/$operation" /witness --bind
    fi
    env -i PATH=/usr/local/bin:/usr/bin:/bin "${launch[@]}" /usr/bin/bwrap \
    --unshare-net --unshare-user --unshare-ipc --unshare-pid --unshare-uts \
    --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind "$rt/node/bin/node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${mounts[@]}" --ro-bind "$PWD" "$PWD" --ro-bind "$host/bwrap" "$host/bwrap" \
    --ro-bind "$host/home/.cache" "$host/home/.cache" \
    --ro-bind "$host/home/.local/share/uv/python" "$host/home/.local/share/uv/python" \
    --chdir "$PWD" --remount-ro / --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m "cloud.codex.p23.$module" "$operation"
done
