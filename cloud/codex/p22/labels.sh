#!/usr/bin/env bash
# Recheck every historical fail and control in a separate offline installation.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    verify|grade|audit|rebuild) ;;
    *) exit 2 ;;
esac
base=/workspace/cairn-progress/P20/C
data=/workspace/cairn-progress/P22
[[ -f $data/E/graded/upstream.json && ! -L $data/E/graded/upstream.json ]]
mounts=()
mount_private() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
mount_private "$base/wheels" "$base/wheels"
mount_private "$base/reader-wheel" "$base/reader-wheel"
source_file=$base/verified.parquet
[[ -f $source_file && -O $source_file && $(realpath "$source_file") == "$source_file" ]]
mounts+=(--ro-bind "$source_file" "$source_file")
mount_private "$data/P/archives" /archives/E
mount_private "$data/G/archives" /archives/G
mount_private "$data/M/G/archives" /archives/M
mount_private "$data/E/graded" /audit/E
mount_private "$data/G/graded" /audit/G
mount_private "$data/M/G/graded" /audit/M
if [[ $1 == grade ]]; then
    mount_private "$data/L/graded" /graded --bind
else
    mount_private "$data/L/graded" /graded
fi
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
    -- .venv/bin/python -B -m cloud.codex.p22.labels "$1"
