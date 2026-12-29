#!/usr/bin/env bash
# One scheduled round per invocation. All submissions precede adjudication.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
area=/workspace/cairn-progress/P23
[[ ! -L $area && -O $area && $(realpath "$area") == "$area" ]]
exec 9<"$area"
flock -n 9
trial() { bash cloud/codex/p23/trial.sh "$1"; }
case "$1" in
    practice) id=p ;;
    r[1-4]) id=${1#r} ;;
    finish-e|finish-f)
        phase=${1#finish-}
        trial "settle-$phase"
        trial "rejudge-$phase"
        if [[ $phase == e ]]; then suite=practice; else suite=study; fi
        bash cloud/codex/p23/compat.sh "$suite"
        trial "close-$phase"
        exit 0 ;;
    *) exit 2 ;;
esac
trial "$1"
trial "judge-$id"
trial "seal-$id"
