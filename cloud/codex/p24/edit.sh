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
disconnected_client() {
    [[ -S /var/run/docker.sock ]]
    launch=(.venv/bin/python -B -m cloud.codex.p24.lab supervise)

}
module=modify
add "$base/material/subjects" /subjects
add "$base/material/prior" /prior
case "$1" in
    checkedit|edits)
        disconnected_client
        add "$base/$1" /out --bind
        add "$base/$1-witness" /witness --bind ;;
    validate|recover|assess|repeat|audit)
        data=edits
        if [[ $1 == validate ]];then data=checkedit;fi
        add "$base/$data" /out
        add "$base/$data-witness" /witness
        if [[ $1 == assess || $1 == repeat || $1 == audit ]];then
            module=verdict
            add "$base/material/labels" /labels
            add /workspace/cairn-p17-input/dotenv /builders
            if [[ $1 == assess ]];then
                add "$base/grade" /grade --bind
            else
                add "$base/grade" /grade
                if [[ $1 == repeat ]];then
                    add "$base/repeat" /repeat --bind
                else
                    add "$base/repeat" /repeat
                    add "$base/report" /report --bind
                fi
            fi
        fi ;;
    *) exit 2 ;;
esac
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
