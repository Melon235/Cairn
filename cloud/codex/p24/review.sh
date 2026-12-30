#!/usr/bin/env bash
# Offline public review only. No real credentials, launch option, writable repository or Docker.
set +x
set -euo pipefail
umask 077
ulimit -c 0
invalid() {
    printf '%s\n' '{"status":"INVALID","authorized":false}'
    exit 1
}
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]] || invalid
case "$1" in
    review|plan) ;;
    *) invalid ;;
esac
cd /workspace/Cairn
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && ! -L "$host/bwrap" && -O "$host/bwrap" ]]
cmp /usr/bin/bwrap "$host/bwrap"
env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --disable-userns --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --ro-bind "$rt" "$rt" --ro-bind "$PWD" "$PWD" --proc /proc --dev /dev --tmpfs /tmp \
    --chdir "$PWD" --remount-ro / --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp \
    --setenv LANG C.UTF-8 -- .venv/bin/python -B -X pycache_prefix=/tmp/empty -m cloud.codex.p24.review "$1"
