#!/usr/bin/env bash
# Only public VM inputs are shared with the previous runs. Volumes are disposable.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
lab=/workspace/cairn-progress/P23
base=/workspace/cairn-progress/P20/D
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=()
check() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
}
add() {
    check "$1"
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
check "$base"
check "$lab/D/work"
for key in linux packages pg-runtime.tar; do
    path=$base/$key
    [[ $(realpath "$path") == "$path" && -O $path && ! -L $path ]]
    mounts+=(--ro-bind "$path" "$path")
done
case "$1" in
    cuts|synthetic|schedule|headroom|transfer)
        module=pressure
        add "$lab/D/controls" /out --bind ;;
    controls)
        module=pressure
        add "$lab/D/controls" /out ;;
    probe|rebuild)
        module=fleet
        add "$lab/D/$1" /out --bind ;;
    cold|recapture)
        module=fleet
        add "$lab/F/frozen" /frozen
        add "$lab/D/rebuild" /tested
        add "$lab/D/$1" /out --bind ;;
    *) exit 2 ;;
esac
work=$(mktemp -d "$lab/D/work/check.XXXXXXXXXX")
trap 'rmdir -- "$work"' EXIT
env -i PATH=/usr/bin:/bin .venv/bin/python -B -m cloud.codex.p23.supervise \
    /usr/bin/bwrap --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" \
    --ro-bind "$host/home/.cache/uv" "$host/home/.cache/uv" \
    --ro-bind "$host/home/.cache/cairn-codex/uv-0.12.8" "$host/home/.cache/cairn-codex/uv-0.12.8" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind /etc/hosts /etc/hosts \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev --tmpfs "$base" \
    "${mounts[@]}" --bind "$work" "$base/${work##*/}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m "cloud.codex.p23.$module" "$1"
