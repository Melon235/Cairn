#!/usr/bin/env bash
# Public materials only. No Docker, private mounts, host network or database sockets.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    materials|dotenv|sqlite|bottle|integrity) ;;
    *) exit 2 ;;
esac
cd /workspace/Cairn
ops=$PWD/cloud/codex/p17/tasks
cases=$PWD/cloud/codex/p18/tasks
extras=/workspace/cairn-p18-input
host=/workspace/.cairn-p1
uv=$host/home/.cache/cairn-codex/uv-0.12.8/bin/uv
python=$(realpath .venv/bin/python)
rt=$(dirname "$(dirname "$python")")
inputs=/workspace/cairn-p17-input
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* ]]
[[ -x $uv && -d $inputs && ! -L $inputs && -O $inputs && $(stat -c %a "$inputs") == 700 ]]
[[ -d $extras && ! -L $extras && -O $extras && $(stat -c %a "$extras") == 700 ]]
cmp /usr/bin/bwrap "$host/bwrap"
exec env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" /runtime --ro-bind "$uv" /uv \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind "$cases" /cases --ro-bind "$extras" /extra \
    --ro-bind "$ops" /ops --ro-bind "$inputs" /input --tmpfs /tmp --proc /proc --dev /dev \
    --chdir /tmp --remount-ro / --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- /runtime/bin/python3.11 -ISB /cases/exercise.py "$1"
