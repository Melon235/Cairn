#!/usr/bin/env bash
# Compare only after a complete observation chain. Mount a single study read-only.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    contrast|narratives) ;;
    *) exit 2 ;;
esac
base=/workspace/cairn-progress/P20/C
[[ -d $base && -O $base && $(stat -c %a "$base") == 700 && $(realpath "$base") == "$base" ]]
extension=$base/extension
[[ -d $extension && -O $extension && $(stat -c %a "$extension") == 700 && $(realpath "$extension") == "$extension" ]]
inputs=(wheels reader-wheel verified.parquet extension/review)
if [[ $1 == contrast ]]; then
    sealed=$base/contrast
    inputs+=(contrast predictions subject archives)
else
    sealed=$extension/predictions
    inputs+=(extension/predictions extension/subject extension/archives)
fi
[[ -f $sealed/complete && ! -L $sealed/complete && $(stat -c %a "$sealed/complete") == 400 ]]
mkdir -p "$extension/review"
mounts=()
for key in "${inputs[@]}"; do
    path=$base/$key
    [[ $(realpath "$path") == "$path" && -O $path ]]
    if [[ -d $path ]]; then
        [[ $(stat -c %a "$path") == 700 ]]
    else
        [[ $key == verified.parquet && -f $path ]]
    fi
    if [[ $key == extension/review && ! -e $path/$1.csv ]]; then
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
    --unshare-all --unshare-user --disable-userns --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" --ro-bind "$uv" "$uv" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind /etc/hosts /etc/hosts \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev --tmpfs "$base" \
    "${mounts[@]}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m cloud.codex.p20.follow.score "$1"
