#!/usr/bin/env bash
# Custodian-only diagnostic. No output volume, network, client, or Docker socket.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ $# == 1 && $1 == inspect && -z ${GITHUB_ACTIONS:-} ]] || exit 2
cd /workspace/Cairn
host=/workspace/.cairn-p1
base=/workspace/cairn-progress/P24/C/revision
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* ]]
[[ -O $host && ! -L $host && -O "$host/bwrap" && ! -L "$host/bwrap" ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
for part in seal/subjects seal/labels cases; do
    f=$base/$part
    [[ -d "$f" && -O "$f" && ! -L "$f" && $(realpath "$f") == "$f" && $(stat -c %a "$f") == 700 ]]
    mounts+=(--ro-bind "$f" "/${part##*/}")
done
exec env -i PATH=/usr/local/bin:/usr/bin:/bin .venv/bin/python -B -m cloud.codex.p24.supervise /usr/bin/bwrap \
    --unshare-all --unshare-user --disable-userns --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --proc /proc --dev /dev --tmpfs /tmp "${mounts[@]}" --ro-bind "$PWD" "$PWD" \
    --chdir "$PWD" --remount-ro / --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- .venv/bin/python -B -X pycache_prefix=/tmp/empty \
    -m cloud.codex.p24.follow.explain "$1"
