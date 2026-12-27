#!/usr/bin/env bash
# Read-only postmortem. The diagnostic never mounts assessment or observation data writable.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && $1 == repeat && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P20/C
[[ -d $base && -O $base && $(realpath "$base") == "$base" && $(stat -c %a "$base") == 700 ]]
host=/workspace/.cairn-p1
uv=$host/home/.cache/cairn-codex/uv-0.12.8/bin/uv
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -x $uv ]]
cmp "$host/bwrap" /usr/bin/bwrap
inputs=()
for item in verified.parquet wheels reader-wheel archives predictions subject assessment; do
    [[ $(realpath "$base/$item") == "$base/$item" && -O $base/$item ]]
    inputs+=(--ro-bind "$base/$item" "$base/$item")
done
exec env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" --ro-bind "$uv" "$uv" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind /etc/hosts /etc/hosts \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev --tmpfs "$base" \
    "${inputs[@]}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m cloud.codex.p20.recheck
