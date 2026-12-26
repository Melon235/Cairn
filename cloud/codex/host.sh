#!/usr/bin/env bash
# Adapter for the managed Debian Codex Cloud image. Run as the task user.
set +x
set -euo pipefail
umask 077
unset DEEPSEEK_API_KEY DEEPSEEK_BASE_URL OPENAI_API_KEY DSH_HOME CAIRN_DSN CAIRN_CONFIG
cd "$(dirname "$0")/../.."
[[ $# == 1 ]] || exit 2
mode=$1
case "$mode" in
    setup|setup-host|public|doctor|smoke|interface|yard|offline|rehearse|controls) ;;
    *) echo 'Unknown Cloud mode.' >&2; exit 2 ;;
esac

root=/workspace/.cairn-p1
rt=/opt/codex/runtimes/codex-primary-runtime/dependencies
node=$(readlink -f "$(command -v node)")
home=$root/home
box=$root/bwrap
[[ -x $node && -O $root && ! -L $root && -O $box && ! -L $box ]]
cmp /usr/bin/bwrap "$box"

# Docker publishes into the VM's loopback, not the controller's network
# namespace. Export only this run's disposable PG port via a private socket.
serve_pg() {
    local dir=$1 id port
    while [[ ! -f $dir/id ]]; do sleep 0.2; done
    read -r id <"$dir/id"
    [[ $id =~ ^[0-9a-f]{64}$ ]]
    local docker=(/usr/local/bin/docker --host=unix:///var/run/docker.sock)
    [[ $("${docker[@]}" inspect --format '{{index .Config.Labels "org.cairn.test"}} {{.Config.Image}}' "$id") == 'flash-offline postgres:17.8-alpine' ]]
    port=$("${docker[@]}" port "$id" 5432/tcp)
    [[ $port =~ ^127\.0\.0\.1:[0-9]+$ ]]
    exec env -i /usr/bin/systemd-socket-activate --listen="$dir/pg.sock" \
        /usr/lib/systemd/systemd-socket-proxyd "$port"
}

args=(--unshare-net --ro-bind "$home/.cache/cairn-codex" "$home/.cache/cairn-codex"
      --ro-bind "$home/.local/share/uv/python" "$home/.local/share/uv/python"
      --ro-bind "$PWD" "$PWD")
proxy=()
if [[ $mode == setup* ]]; then
    args=(--bind "$home" "$home" --bind "$PWD" "$PWD")
    for key in HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy; do
        if [[ -n ${!key:-} ]]; then proxy+=(--setenv "$key" "${!key}"); fi
    done
else
    if [[ $mode == rehearse || $mode == controls ]]; then
        # Bind one report directory, never the private parent or a signing key.
        reports=/workspace/.cairn-p15-private/reports
        [[ $(realpath "$reports") == "$reports" && -O $reports && $(stat -c %a "$reports") == 700 ]]
        out=$(mktemp -d "$reports/rehearsal.XXXXXXXX")
    else
        out=$(mktemp -d /tmp/cairn-cloud.XXXXXXXX)
    fi
    echo "Private Cloud report: $out"
    args+=(--bind "$out" /run/cairn-report)
    if [[ $mode != public ]]; then
        [[ -S /var/run/docker.sock ]]
        args+=(--bind /var/run/docker.sock /run/docker.sock)
    fi
    if [[ $mode != public && $mode != doctor ]]; then
        bridge=$(mktemp -d /tmp/cairn-bridge.XXXXXXXX)
        args+=(--bind "$bridge" /run/cairn-pg)
        serve_pg "$bridge" >"$out/bridge.log" 2>&1 &
        relay=$!
        cleanup() {
            kill "$relay" 2>/dev/null || :
            wait "$relay" 2>/dev/null || :
            rm -f -- "$bridge/pending" "$bridge/id" "$bridge/pg.sock"
            rmdir "$bridge"
        }
        trap cleanup EXIT
    fi
fi

# No personal home or provider environment. Keep /tmp ephemeral, including
# synthetic profiles. The original worker creates its own, stricter sandbox.
bwrap --unshare-user --unshare-pid --unshare-ipc --unshare-uts --die-with-parent --cap-drop ALL \
    --ro-bind /usr /usr --ro-bind "$box" /usr/bin/bwrap --symlink usr/lib /lib \
    --symlink usr/lib64 /lib64 --symlink usr/bin /bin --tmpfs /usr/local/bin \
    --ro-bind "$node" /usr/local/bin/node --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --ro-bind /usr/local/bin/git /usr/local/bin/git \
    --ro-bind "$rt/node" "$rt/node" --ro-bind "$rt/python" "$rt/python" \
    --ro-bind /etc/ssl /etc/ssl --ro-bind /etc/resolv.conf /etc/resolv.conf \
    --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/passwd /etc/passwd \
    --ro-bind /etc/group /etc/group --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --dev /dev --proc /proc --tmpfs /tmp --dir /run --symlink /run /var/run \
    "${args[@]}" --chdir "$PWD" --clearenv "${proxy[@]}" \
    --setenv HOME "$home" --setenv LANG C.UTF-8 \
    --setenv PATH "$rt/node/bin:$rt/python/bin:/usr/local/bin:/usr/bin:/bin" \
    --setenv UV_LINK_MODE copy --setenv UV_SYSTEM_CERTS true \
    --setenv PIP_CERT /etc/ssl/certs/ca-certificates.crt \
    --setenv NODE_EXTRA_CA_CERTS /etc/ssl/certs/ca-certificates.crt --setenv npm_config_logs_max 0 \
    -- bash -ec 'test "$(node -v)" = "$(PATH=/usr/local/bin:/usr/bin:/bin node -v)"
        exec bash cloud/codex/run.sh "$1"' cairn "$mode"
