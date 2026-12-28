#!/usr/bin/env bash
# Grader only. No answers available to any historical reader.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P20/C
data=/workspace/cairn-progress/P22
originals=$data/G
mounts=()
case "$1" in
    grade|audit|rebuild) prefix="" ;;
    remaining-grade|remaining-audit|remaining-rebuild)
        data=$data/M
        originals=$data/G
        prefix=remaining ;;
    current-grade|current-audit|current-rebuild)
        data=$data/I
        prefix=current ;;
    repair-grade|repair-audit|repair-rebuild)
        data=$data/J
        prefix=repair ;;
    *) exit 2 ;;
esac
if [[ -n $prefix ]]; then
    set -- "${1#*-}"
    if [[ $1 != grade ]]; then
        folder=$PWD/cloud/codex/p22
        for name in unseen.json paired.json; do
            [[ -f $folder/$prefix-$name && ! -L $folder/$prefix-$name && ! -L $folder/$name ]]
            mounts+=(--ro-bind "$folder/$prefix-$name" "$folder/$name")
        done
    fi
fi
[[ -f $data/G/observed/complete.json && ! -L $data/G/observed/complete.json ]]
mount_private() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
mount_private "$base/wheels" "$base/wheels"
mount_private "$base/reader-wheel" "$base/reader-wheel"
source_file=$base/verified.parquet
[[ -f $source_file && -O $source_file && $(realpath "$source_file") == "$source_file" ]]
mounts+=(--ro-bind "$source_file" "$source_file")
mount_private "$originals/archives" /archives
mount_private "$originals/inputs" /subjects
mount_private "$data/G/observed" /audit
if [[ $1 == grade ]]; then
    mount_private "$data/G/graded" /graded --bind
else
    mount_private "$data/G/graded" /graded
fi
if [[ $prefix == remaining ]]; then set -- "remaining-$1"; fi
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
    -- .venv/bin/python -B -m cloud.codex.p22.paired "$1"
