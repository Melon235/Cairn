#!/usr/bin/env bash
# Replay hidden test labels only after all 24 predictions are sealed.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    controls|score|grade|audit) ;;
    *) exit 2 ;;
esac
base=/workspace/cairn-progress/P20/C
[[ -d $base && -O $base && $(stat -c %a "$base") == 700 && $(realpath "$base") == "$base" ]]
inputs=(wheels reader-wheel)
if [[ $1 != controls ]]; then
    [[ -f $base/predictions/complete && ! -L $base/predictions/complete ]]
    mkdir -p "$base/assessment"
    inputs+=(subject predictions verified.parquet archives assessment)
fi
mounts=()
for key in "${inputs[@]}"; do
    path=$base/$key
    [[ $(realpath "$path") == "$path" && -O $path ]]
    if [[ -d $path ]]; then
        [[ $(stat -c %a "$path") == 700 ]]
    else
        [[ $key == verified.parquet && -f $path ]]
    fi
    if [[ $key == assessment && $1 == grade ]]; then
        mounts+=(--bind "$path" "$path")
    else
        mounts+=(--ro-bind "$path" "$path")
    fi
done
host=/workspace/.cairn-p1
uv=$host/home/.cache/cairn-codex/uv-0.12.8/bin/uv
python=$(realpath .venv/bin/python)
rt=$(dirname "$(dirname "$python")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -x $uv ]]
cmp /usr/bin/bwrap "$host/bwrap"
exec env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" --ro-bind "$uv" "$uv" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind /etc/hosts /etc/hosts \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev --tmpfs "$base" \
    "${mounts[@]}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m cloud.codex.p20.blind.judge "$1"
