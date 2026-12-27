#!/usr/bin/env bash
# Disposable wheel tests and offline rehearsals. Only the supervisor sees Docker.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
services=(--ro-bind /var/run/docker.sock /run/docker.sock)
case "$1" in
    narrative-smoke)
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        command=(cloud.codex.p20.follow.run "$1")
        ;;
    contrast|narratives)
        base=/workspace/cairn-progress/P20/C
        input=$base/subject
        target=$base/contrast
        if [[ $1 == narratives ]]; then
            input=$base/extension/subject
            target=$base/extension/predictions
        fi
        [[ -d $base && ! -L $base && -O $base && $(stat -c %a "$base") == 700 && $(realpath "$base") == "$base" ]]
        mkdir -p "$target"
        for path in "$input" "$target"; do
            [[ -d $path && ! -L $path && -O $path && $(stat -c %a "$path") == 700 && $(realpath "$path") == "$path" ]]
        done
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops --ro-bind "$input" /blind --bind "$target" /results)
        command=(cloud.codex.p20.follow.run "$1")
        ;;
    blind|blind-smoke)
        base=/workspace/cairn-progress/P20/C
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        if [[ $1 == blind ]]; then
            for path in "$base" "$base/subject" "$base/predictions"; do
                [[ -d $path && ! -L $path && -O $path && $(stat -c %a "$path") == 700 && $(realpath "$path") == "$path" ]]
            done
            services+=(--ro-bind "$base/subject" /blind --bind "$base/predictions" /results)
        fi
        command=(cloud.codex.p20.blind.run "$1")
        ;;
    client|client-smoke|client-guards)
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops)
        command=(cloud.codex.p20.suite supervisor "$1")
        ;;
    opening|regression|edges)
        inputs=/workspace/cairn-p17-input
        [[ -d $inputs && ! -L $inputs && -O $inputs && $(stat -c %a "$inputs") == 700 ]]
        services+=(--ro-bind "$PWD/cloud/codex/p17/tasks" /ops --ro-bind "$inputs" /input)
        command=(cloud.codex.p20.suite supervisor "$1")
        ;;
    *) exit 2 ;;
esac
if [[ ${services[0]} == --ro-bind ]]; then [[ -S /var/run/docker.sock ]]; fi
host=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
[[ -O $host && ! -L $host && -O $host/bwrap && ! -L $host/bwrap ]]
cmp /usr/bin/bwrap "$host/bwrap"
env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-ipc --unshare-pid --unshare-uts --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --tmpfs /usr/local/bin --ro-bind "$rt/node/bin/node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --ro-bind "$rt" "$rt" --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${services[@]}" --ro-bind "$PWD" "$PWD" \
    --ro-bind "$host/bwrap" "$host/bwrap" --ro-bind "$host/home/.cache" "$host/home/.cache" \
    --ro-bind "$host/home/.local/share/uv/python" "$host/home/.local/share/uv/python" \
    --chdir "$PWD" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m "${command[@]}"
