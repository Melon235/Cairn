#!/usr/bin/env bash
# Run only between experiments. Compile third-party Python sources, without importing them.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 0 && -z ${GITHUB_ACTIONS:-} ]]
packages=$PWD/.venv/lib/python3.11/site-packages
[[ -d $packages && -O $packages && $(realpath "$packages") == "$packages" ]]
[[ -z "$(find "$packages" -type l -print -quit)" ]]
python=$(realpath .venv/bin/python)
runtime=/workspace/.cairn-p1/home/.local/share/uv/python
[[ $python == "$runtime"/cpython-3.11.16-*/bin/python3.11 ]]
exec env -i PATH=/usr/bin:/bin /usr/bin/bwrap \
    --unshare-all --unshare-user --disable-userns --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr/lib /usr/lib --symlink usr/lib /lib --ro-bind-try /usr/lib64 /usr/lib64 \
    --symlink usr/lib64 /lib64 --ro-bind "$runtime" "$runtime" --dev /dev --proc /proc \
    --tmpfs /tmp --bind "$packages" /packages --chdir /tmp --remount-ro / --clearenv -- \
    "$python" -ISB -m compileall --invalidation-mode checked-hash -q -f /packages
