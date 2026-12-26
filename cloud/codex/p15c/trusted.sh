#!/usr/bin/env bash
# Only a direct owner instruction can authorize either paid-path mode.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ ! -v GITHUB_ACTIONS ]]
node=/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node
state=/workspace/.cairn-p15-private
chain="$PWD/cloud/codex/p15c/chain"
[[ -x $node && -d $state && ! -L $state && -d .git && ! -L .git ]]
mounts=()
case "${1:-}" in
    --verify|--status)
        [[ $# == 1 ]]
        unset DEEPSEEK_API_KEY ;;
    --certify)
        [[ $# == 2 && $2 =~ ^[a-f0-9]{40}$ && -d $chain && ! -L $chain ]]
        unset DEEPSEEK_API_KEY
        mounts+=(--bind "$chain" "$chain") ;;
    --approved-once|--approved-execute)
        [[ $# == 3 && $2 =~ ^[a-f0-9]{40}$ && $3 =~ ^[a-f0-9]{64}$ ]]
        mounts+=(--bind "$state" "$state" --bind "$PWD/.git" "$PWD/.git") ;;
    *) exit 2 ;;
esac
unset OPENAI_API_KEY DEEPSEEK_BASE_URL CAIRN_DSN CAIRN_CONFIG DSH_HOME NODE_OPTIONS NODE_PATH \
      YARD_SPEC CAIRN_REQUEST_SPEC CAIRN_SYNTHETIC_SPEC PYTHONPATH PYTHONHOME PYTHONOPTIMIZE SSLKEYLOGFILE
if [[ $1 != --status ]]; then
    env -i HOME="$HOME" PATH=/usr/local/bin:/usr/bin:/bin \
        .venv/bin/python -IB cloud/codex/p15c/precheck.py
    for folder in /tmp/cairn-cloud.????????; do
        [[ -O $folder && -d $folder && ! -L $folder ]] || continue
        if [[ -f $folder/audit.json || -f $folder/yard.log ]]; then
            mounts+=(--ro-bind "$folder" "$folder")
        fi
    done
fi
exec /usr/bin/bwrap --unshare-user --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp "${mounts[@]}" \
    --ro-bind /proc/sys/kernel/random/boot_id /tmp/outer-boot-witness \
    --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --setenv PATH /usr/local/bin:/usr/bin:/bin -- \
    .venv/bin/python -IB cloud/codex/p15c/entry.py "$@"
