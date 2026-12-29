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

module=trial
mode=$1
case "$mode" in
  init-e|init-f)
    case "$mode" in init-e) stage=E; marks=(1 again) ;; init-f) stage=F; marks=(1 2 3 4 again) ;; esac
    area=$base/$stage
    [[ ! -L $area && -O $area && $(realpath "$area") == "$area" && $(stat -c %a "$area") == 700 ]]
    # A second initialization cannot clear an existing claim, counter or grade.
    mkdir -m 700 "$area/ledger"
    if [[ ! -d $area/compat ]]; then mkdir -m 700 "$area/compat"; fi
    mkdir -m 700 "$area/ledger"/{keys,ordinary,packets,rounds,runs} "$area"/{witness,grades}
    for id in "${marks[@]}"; do
      mkdir -m 700 "$area/ledger/packets/$id" "$area/grades/$id"
    done
    if [[ $stage == F ]]; then mkdir -m 700 "$area/frozen"; fi
    exit 0 ;;
  practice|r[1-4]|mask-[p1-4]|judge-[p1-4]|seal-[p1-4]|settle-[ef]|rejudge-[ef]|close-[ef]|audit-[ef]|handoff|check-[ef]) ;;
  *) exit 2 ;;
esac
case "$mode" in
  practice|*-p|*-e) stage=E; batch=practice ;;
  *) stage=F; batch=study ;;
esac
case "$mode" in
  practice|*-p) step=1 ;;
  r[1-4]|*-[1-4]) step=${mode: -1} ;;
  *) step=0 ;;
esac
area=$base/$stage
ledger=$area/ledger
[[ -O $ledger && ! -L $ledger && $(realpath "$ledger") == "$ledger" ]]
exec 8<"$ledger"
flock -n 8
builders
add "$base/A/seal/participant" /vault/participant
add "$base/A/seal/public" /vault/public
if [[ $mode == judge-* || $mode == rejudge-* ]]; then
    module=blind
    if [[ $step == 0 ]]; then label=again; verb=regrade; else label=$step; verb=grade; fi
    add "$base/A/seal/judge" /vault/judge
    add "$ledger/packets/$label" /anonymous
    add "$area/grades/$label" /out --bind
else
    add "$base/A/seal/responder" /vault/responder
    add "$area/grades" /grades
    if [[ $mode == close-* || $mode == audit-* ]]; then add "$area/compat" /conform; fi
    mounts+=(--dir "/round$step" --dir "/$batch")
    if [[ $stage == F ]]; then
        add "$base/E/ledger" /calibration
        if [[ $mode == handoff ]]; then
            add "$area/frozen" /prefix --bind
        elif [[ $step == 4 || $step == 0 && $mode != check-f ]]; then
            add "$area/frozen" /prefix
            add "$base/D/cold" /cold
        fi
    fi
    verb=${mode%%-*}
    writable=--bind
    owner=--ro-bind
    case "$mode" in
        practice|r[1-4])
            disconnected_client
            owner=--bind
            case "$mode" in practice) verb=practice ;; r4) verb=continue ;; *) verb=initial ;; esac ;;
        audit-*|handoff|check-*) writable=--ro-bind ;;
    esac
    add "$ledger" /book "$writable"
    add "$area/witness" /witness "$owner"
fi
set -- "$verb"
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
