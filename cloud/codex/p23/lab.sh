#!/usr/bin/env bash
# The host relay serves disposable databases only. All clients are two more namespaces down.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P23
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
mounts=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
add() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    mounts+=("${3:---ro-bind}" "$1" "$2")
}
launch=(.venv/bin/python -B -m cloud.codex.p23.supervise)
disconnected_client() {
    [[ -S /var/run/docker.sock ]]
    launch=(.venv/bin/python -B -m cloud.codex.p23.lab supervise)

}
builders() {
    add /workspace/cairn-p17-input/dotenv /builders
}
case "$1" in
    demo|four|four-audit)
        module=demo
        builders
        if [[ $1 == four-audit ]]; then
            add "$base/B/four" /audit
        else
            disconnected_client
            add "$base/B/$1" /out --bind
            add "$base/B/$1-witness" /witness --bind
        fi
        if [[ $1 == four-audit ]]; then add "$base/B/four-witness" /witness; fi ;;
    probes)
        module=probes
        builders
        add "$base/C/inputs" /inputs
        add "$base/C/source" /source
        add "$base/C/seal" /out --bind ;;
    long|adjacent|score|probe-audit)
        module=mechanism
        add "$base/C/seal/subjects" /subjects
        if [[ $1 == long || $1 == adjacent ]]; then
            disconnected_client
            add "$base/C/$1" /out --bind
        else
            add "$base/C/seal/labels" /labels
            add "$base/C/long" /long
            add "$base/C/adjacent" /adjacent
            if [[ $1 == score ]]; then add "$base/C/results" /out --bind; fi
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
    .venv/bin/python -B -m "cloud.codex.p23.$module" "$1"
