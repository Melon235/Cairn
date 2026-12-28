#!/usr/bin/env bash
# Trusted lab supervisor with a private, short-lived work volume. No docker or IP route.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in transfer|cuts|synthetic|schedule|headroom|audit) ;; *) exit 2 ;; esac
base=/workspace/cairn-progress/P20/D
[[ -d $base && -O $base && $(realpath "$base") == "$base" && $(stat -c %a "$base") == 700 ]]
out=/workspace/cairn-progress/P21/C/records
[[ -d $out && -O $out && $(realpath "$out") == "$out" && $(stat -c %a "$out") == 700 ]]
access=--bind
if [[ $1 == audit ]]; then access=--ro-bind; fi
mounts=("$access" "$out" /out)
for key in linux packages pg-runtime.tar; do
    path=$base/$key
    [[ $(realpath "$path") == "$path" && -O $path && ! -L $path ]]
    mounts+=(--ro-bind "$path" "$path")
done
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
work=$(mktemp -d "$base/check.XXXXXXXXXX")
trap 'rmdir -- "$work"' EXIT
env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" \
    --ro-bind "$host/home/.cache/uv" "$host/home/.cache/uv" \
    --ro-bind "$host/home/.cache/cairn-codex/uv-0.12.8" "$host/home/.cache/cairn-codex/uv-0.12.8" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind /etc/hosts /etc/hosts \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev --tmpfs "$base" \
    "${mounts[@]}" --bind "$work" "$work" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m cloud.codex.p21.deploy "$1" "$work"
