#!/usr/bin/env bash
# Only local fixtures. Hide the production identity, the host home and host tmp.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} ]]
case "$1" in
    full) tests=(tests/integration/p15b_case.py::test_batch) ;;
    controls) tests=(tests/integration/yard_cloud_approval.py tests/integration/p15b_case.py
                    tests/unit/test_yard_trial.py tests/unit/test_yard_diagnostics.py
                    -k "not test_batch") ;;
    continuity) tests=(tests/integration/p15c_case.py) ;;
    *) exit 2 ;;
esac
node=/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin/node
exec env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bwrap \
    --unshare-user --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --tmpfs /home --tmpfs /workspace \
    --ro-bind "$PWD" "$PWD" --ro-bind /workspace/.cairn-p1 /workspace/.cairn-p1 \
    --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    --chdir "$PWD" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
    --setenv HOME /tmp --setenv LANG C.UTF-8 -- \
    .venv/bin/python -B -m pytest -qs -p no:cacheprovider --tb=short "${tests[@]}"
