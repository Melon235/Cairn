#!/usr/bin/env bash
# The inspection process never mounts a session directory, database or external signer.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P23/A
host=/workspace/.cairn-p1
rt=$(dirname "$(dirname "$(realpath .venv/bin/python)")")
[[ $rt == "$host"/home/.local/share/uv/python/cpython-3.11.16-* && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=()
add() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
add "$base/inputs" /inputs
add /workspace/cairn-p17-input/dotenv /builders
module=freeze
case "$1" in
  upstream) module=sources ;;
  precheck|qualify|repeat)
    add "$base/source" /source
    add "$base/$1" /out --bind ;;
  seal)
    add "$base/source" /source
    add "$base/qualify" /first
    add "$base/repeat" /second
    add "$base/seal" /out --bind ;;
  audit)
    add "$base/seal" /vault
    add "$base/qualify" /first
    add "$base/repeat" /second ;;
  *) exit 2 ;;
esac
exec env -i PATH=/usr/local/bin:/usr/bin:/bin .venv/bin/python -B -m cloud.codex.p23.supervise \
    /usr/bin/bwrap --unshare-all --unshare-user --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local/bin --ro-bind "$host/bwrap" /usr/bin/bwrap --ro-bind "$rt" "$rt" \
    --ro-bind "$host/home/.cache/cairn-codex/uv-0.12.8" "$host/home/.cache/cairn-codex/uv-0.12.8" \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind "$PWD" "$PWD" --tmpfs /tmp --proc /proc --dev /dev \
    "${mounts[@]}" --chdir "$PWD" --remount-ro / --clearenv \
    --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    -- .venv/bin/python -B -m "cloud.codex.p23.$module" "$1"
