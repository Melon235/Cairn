#!/usr/bin/env bash
# The host relay serves disposable databases only. All clients are two more namespaces down.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P24/C/revision
prev=/workspace/cairn-progress/P23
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
    launch=(.venv/bin/python -B -m cloud.codex.p24.follow.lab supervise)

}
module=follow.run
case "$1" in
    smoke|history)
        disconnected_client
        add "$prev/C/seal/subjects" /subjects
        add "$base/$1" /out --bind ;;
    cases)
        disconnected_client
        add "$base/seal/subjects" /subjects
        add "$base/cases" /out --bind ;;
    reconcile|links|auditlinks)
        add "$prev/C/seal/subjects" /subjects
        if [[ $1 == reconcile ]];then
            add "$base/smoke" /smoke
        else
            add "$prev/C/seal/labels" /labels
            add "$base/history" /history
            if [[ $1 == links ]];then add "$base/report" /out --bind
            else add "$base/report" /out; fi
        fi ;;
    score|audit)
        add "$base/seal/subjects" /subjects
        add "$base/seal/labels" /labels
        add "$base/cases" /cases
        if [[ $1 == score ]];then add "$base/report" /out --bind
        else add "$base/report" /out; fi ;;
    stress|auditstress)
        module=follow.stress
        add "$base/seal/subjects" /subjects
        add "$base/seal/labels" /labels
        add "$base/cases" /cases
        add "$base/report" /report
        if [[ $1 == stress ]];then add "$base/stress" /out --bind
        else add "$base/stress" /out; fi ;;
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
