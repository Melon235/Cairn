#!/usr/bin/env bash
# Optional. Only the original evidence host can audit the signed aggregate.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 0 && -z ${GITHUB_ACTIONS:-} ]]
old=/workspace/.cairn-p15-private
[[ -O $old && ! -L $old && -d $old/batch && -f $old/started && -f $old/lock ]]
mounts=(--perms 0700 --dir "$old")
for name in batch started lock; do
    [[ ! -L "$old/$name" ]]
    mounts+=(--ro-bind "$old/$name" "$old/$name")
done
exec env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-net --unshare-ipc --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --dev /dev --proc /proc --tmpfs /tmp \
    --ro-bind "$PWD" "$PWD" --ro-bind /workspace/.cairn-p1 /workspace/.cairn-p1 \
    "${mounts[@]}" --chdir "$PWD" --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m cloud.codex.p17.profile
