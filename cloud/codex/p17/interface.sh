#!/usr/bin/env bash
# Choose a CPU from dependency startup time. Run the unchanged acceptance command once.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 0 && -z ${GITHUB_ACTIONS:-} ]]
cpu=$(bash cloud/codex/p17/check.sh placement)
[[ $cpu =~ ^[0-9]+$ ]]
printf 'Selected CPU %s\n' "$cpu"
exec /usr/bin/taskset -c "$cpu" bash cloud/codex/host.sh interface
