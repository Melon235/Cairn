#!/usr/bin/env bash
# Disconnected packaging host. No Docker, account, durable key or main database.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
base=/workspace/cairn-progress/P21/A
mounts=()
mount_private() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
mount_private "$base/inputs" /library
mount_private /workspace/cairn-p17-input/dotenv /builders
case "$1" in
    upstream) ;;
    qualify|seal)
        mount_private "$base/packets" /packets
        mount_private "$base/$1" /output --bind
        if [[ $1 == seal ]]; then mount_private "$base/qualify" /proof; fi ;;
    audit) mount_private "$base/seal" /vault ;;
    *) exit 2 ;;
esac
env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" \
    --ro-bind "$host/home/.cache/cairn-codex/uv-0.12.8" "$host/home/.cache/cairn-codex/uv-0.12.8" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev \
    "${mounts[@]}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m cloud.codex.p21.accept "$1"
