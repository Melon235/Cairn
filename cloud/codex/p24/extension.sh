#!/usr/bin/env bash
# The host relay serves disposable databases only. All clients are two more namespaces down.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P24/D
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
add() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
launch=(.venv/bin/python -B -m cloud.codex.p24.supervise)
module=extension
next="$base/continuation"
add "$base/material/subjects" /subjects
add "$base/material/prior" /prior
add "$base/edits" /original
add "$base/edits-witness" /counters
add "$base/checkpoints" /anchors
write=--ro-bind
case "$1" in
    retire) add "$next/record" /retirement --bind ;;
    inspect) add "$next/record" /retirement ;;
    extend)
        [[ -S /var/run/docker.sock ]]
        launch=(.venv/bin/python -B -m cloud.codex.p24.extension supervise)
        write=--bind
        add "$next/record" /retirement ;;
    finish|reconcile|assess|repeat|audit)
        add "$next/record" /retirement
        if [[ $1 == finish ]];then add "$next/checkpoints" /completed --bind
        else add "$next/checkpoints" /completed; fi
        if [[ $1 == assess || $1 == repeat || $1 == audit ]];then
            add "$base/material/labels" /labels
            add /workspace/cairn-p17-input/dotenv /builders
            if [[ $1 == assess ]];then add "$base/grade" /grade --bind
            else
                add "$base/grade" /grade
                if [[ $1 == repeat ]];then add "$base/repeat" /repeat --bind
                else
                    add "$base/repeat" /repeat
                    add "$base/report" /report --bind
                fi
            fi
        fi ;;
    *) exit 2 ;;
esac
add "$next/edits" /out "$write"
add "$next/witness" /witness "$write"
# Seamless read-only prefix shared with the original independent counter.
# Only empty mount points may be covered. Never hide a non-empty journal.
for n in $(seq -w 1 78); do
    for folder in edits witness; do
        dir="$next/$folder/$n"
        [[ -O $dir && ! -L $dir && $(realpath "$dir") == "$dir" && -d $dir ]]
        [[ -z $(find "$dir" -mindepth 1 -maxdepth 1 -print -quit) ]]
    done
    add "$base/edits/$n" "/out/$n"
    add "$base/edits-witness/$n" "/witness/$n"
done
exec env -i PATH=/usr/local/bin:/usr/bin:/bin "${launch[@]}" /usr/bin/bwrap \
    --unshare-net --unshare-user --unshare-ipc --unshare-pid --unshare-uts \
    --new-session --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind "$rt/node/bin/node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${mounts[@]}" --ro-bind "$PWD" "$PWD" --ro-bind "$host/bwrap" "$host/bwrap" \
    --ro-bind "$host/home/.cache" "$host/home/.cache" \
    --ro-bind "$host/home/.local/share/uv/python" "$host/home/.local/share/uv/python" \
    --chdir "$PWD" --remount-ro / --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m "cloud.codex.p24.$module" "$1"
