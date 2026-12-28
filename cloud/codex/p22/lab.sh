#!/usr/bin/env bash
# P2.2 subjects and scoring in different mount and network namespaces.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
base=/workspace/cairn-progress/P22
originals=$base/G/inputs
services=()
launch=()
results=()
private_mount() {
    [[ -d $1 && -O $1 && ! -L $1 && $(realpath "$1") == "$1" && $(stat -c %a "$1") == 700 ]]
    services+=("${3:---ro-bind}" "$1" "$2")
}

# A confirmation uses separate host storage and read-only result files.
# The controller, subject roles, cost limits and grading remain identical.
case "$1" in
    confirm-collect|confirm-score|confirm-audit|confirm-sessions|confirm-session-audit|confirm-factors|confirm-factor-audit)
        base=$base/F
        prefix=final ;;
    current-collect|current-score|current-audit|current-sessions|current-session-audit|current-factors|current-factor-audit|current-unseen|current-journeys|current-journey-audit)
        base=$base/I
        prefix=current ;;
    repair-collect|repair-score|repair-audit|repair-sessions|repair-session-audit|repair-factors|repair-factor-audit|repair-unseen|repair-journeys|repair-journey-audit)
        base=$base/J
        prefix=repair ;;
    *) prefix="" ;;
esac
if [[ -n $prefix ]]; then
    set -- "${1#*-}"
    files=()
    case "$1" in
        audit) files=(reports.json reports.csv) ;;
        session-audit) files=(sessions.json) ;;
        factor-audit) files=(factors.json) ;;
        journey-audit) files=(journeys.json) ;;
    esac
    folder=$PWD/cloud/codex/p22
    for name in "${files[@]}"; do
        [[ -f $folder/$prefix-$name && ! -L $folder/$prefix-$name && ! -L $folder/$name ]]
        results+=(--ro-bind "$folder/$prefix-$name" "$folder/$name")
    done
fi
command=(cloud.codex.p22.replay "$1")
case "$1" in
    smoke|collect)
        [[ -S /var/run/docker.sock ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
        if [[ $1 == collect ]]; then
            private_mount /workspace/cairn-progress/P21/A/seal/reader /subjects
            private_mount "$base/A/collected" /output --bind
        fi ;;
    score|audit)
        private_mount /workspace/cairn-progress/P21/A/seal/reader /subjects
        private_mount /workspace/cairn-progress/P21/A/seal/tasks /keys
        private_mount "$base/A/collected" /audit
        if [[ $1 == score ]]; then private_mount "$base/A/scored" /output --bind; fi ;;
    sessions|session-audit)
        command=(cloud.codex.p22.sessions "$1")
        if [[ $1 == sessions ]]; then
            [[ -S /var/run/docker.sock ]]
            services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
            launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
            private_mount "$base/B/collected" /output --bind
        else
            private_mount "$base/B/collected" /audit
        fi ;;
    factors|factor-audit|factor-smoke)
        command=(cloud.codex.p22.factors "$1")
        if [[ $1 == factor-audit ]]; then
            private_mount "$base/C/collected" /audit
        else
            [[ -S /var/run/docker.sock ]]
            services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
            launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
            if [[ $1 == factors ]]; then private_mount "$base/C/collected" /output --bind; fi
        fi ;;
    journeys|journey-audit)
        command=(cloud.codex.p22.journeys "$1")
        if [[ $1 == journeys ]]; then
            [[ -S /var/run/docker.sock ]]
            services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
            launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
            private_mount "$base/H/collected" /output --bind
        else
            private_mount "$base/H/collected" /audit
        fi ;;
    recheck)
        command=(cloud.codex.p22.field field)
        [[ -S /var/run/docker.sock ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
        private_mount "$base/P/inputs" /subjects
        private_mount "$base/T/observed" /output --bind ;;
    unseen|unseen-smoke|remaining)
        command=(cloud.codex.p22.unseen "$1")
        [[ -S /var/run/docker.sock ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
        if [[ $1 == remaining ]]; then
            base=$base/M
            originals=$base/G/inputs
        fi
        if [[ $1 == unseen || $1 == remaining ]]; then
            private_mount "$originals" /subjects
            private_mount "$base/G/observed" /output --bind
        fi ;;
    field|field-smoke)
        command=(cloud.codex.p22.field "$1")
        [[ -S /var/run/docker.sock ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        launch=(.venv/bin/python -B -m cloud.codex.p22.lab relay)
        if [[ $1 == field ]]; then
            private_mount "$base/P/inputs" /subjects
            private_mount "$base/E/observed" /output --bind
        fi ;;
    *) exit 2 ;;
esac
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
env -i PATH=/usr/local/bin:/usr/bin:/bin "${launch[@]}" /usr/bin/bwrap --unshare-net \
    --unshare-user --unshare-ipc --unshare-pid --unshare-uts --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind "$rt/node/bin/node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${services[@]}" --ro-bind "$PWD" "$PWD" "${results[@]}" \
    --ro-bind "$host/bwrap" "$host/bwrap" --ro-bind "$host/home/.cache" "$host/home/.cache" \
    --ro-bind "$host/home/.local/share/uv/python" "$host/home/.local/share/uv/python" \
    --chdir "$PWD" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m "${command[@]}"
