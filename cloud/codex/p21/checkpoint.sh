#!/usr/bin/env bash
# Private signed offline receipts only. No task labels, Docker, signing key or restart.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    dry) run=dry ;;
    exercise) run=performance ;;
    *) printf '%s\n' '{"status":"INVALID","authorized":false}'; exit 1 ;;
esac
root=/workspace/cairn-progress/P21/D/$run
[[ -d $root && -O $root && ! -L $root && $(realpath "$root") == "$root" && $(stat -c %a "$root") == 700 ]]
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && ! -L "$host/bwrap" && -O "$host/bwrap" ]]
cmp /usr/bin/bwrap "$host/bwrap"
env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --disable-userns --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --ro-bind "$rt" "$rt" --ro-bind "$PWD" "$PWD" --proc /proc --dev /dev --tmpfs /tmp \
    --ro-bind "$root" /receipts --chdir "$PWD" --remount-ro / --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp \
    --setenv LANG C.UTF-8 -- .venv/bin/python -B -m cloud.codex.p21.checkpoint "$1"
