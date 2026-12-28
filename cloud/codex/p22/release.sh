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
base=/workspace/cairn-progress/P22
mounts=()
mount_private() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
case "$1" in
    confirm-grade|confirm-audit|confirm-rebuild)
        base=$base/F
        prefix=final ;;
    current-grade|current-audit|current-rebuild)
        base=$base/I
        prefix=current ;;
    repair-grade|repair-audit|repair-rebuild)
        base=$base/J
        prefix=repair ;;
    *) prefix="" ;;
esac
if [[ -n $prefix ]]; then
    set -- "${1#*-}"
    files=(factors.json)
    if [[ $1 != grade ]]; then files+=(release.json); fi
    folder=$PWD/cloud/codex/p22
    for name in "${files[@]}"; do
        [[ -f $folder/$prefix-$name && ! -L $folder/$prefix-$name && ! -L $folder/$name ]]
        mounts+=(--ro-bind "$folder/$prefix-$name" "$folder/$name")
    done
fi
mount_private /workspace/cairn-p17-input/dotenv /builders
case "$1" in
    smoke) ;;
    grade|audit|rebuild)
        mount_private "$base/C/collected" /audit
        if [[ $1 == grade ]]; then
            mount_private "$base/D/graded" /graded --bind
        else
            mount_private "$base/D/graded" /graded
        fi ;;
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
    -- .venv/bin/python -B -m cloud.codex.p22.release "$1"
