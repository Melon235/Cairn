#!/usr/bin/env bash
# No production parameters or external proxy in this harness.
set +x
set -euo pipefail
umask 077
ulimit -c 0
[[ -z ${GITHUB_ACTIONS:-} ]]
unset DEEPSEEK_API_KEY DEEPSEEK_BASE_URL OPENAI_API_KEY DSH_HOME CAIRN_DSN CAIRN_CONFIG \
      HTTPS_PROXY HTTP_PROXY ALL_PROXY https_proxy http_proxy all_proxy NODE_OPTIONS
cd /workspace/Cairn
case "${1:-}" in
    rehearsal) tests=(tests/integration/p15b_case.py::test_batch) ;;
    controls) tests=(tests/integration/yard_cloud_approval.py tests/integration/p15b_case.py
                    tests/unit/test_yard_trial.py tests/unit/test_yard_diagnostics.py
                    -k "not test_batch") ;;
    *) exit 2 ;;
esac
reports=/workspace/.cairn-p15-private/reports
[[ -O $reports && $(realpath "$reports") == "$reports" && $(stat -c %a "$reports") == 700 ]]
out=$(mktemp -d "$reports/cloud03b.XXXXXXXX")
echo "Private report: $out"
node=$(readlink -f "$(command -v node)")
bwrap --unshare-user --unshare-pid --die-with-parent --cap-drop ALL \
    --ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --tmpfs /workspace \
    --ro-bind "$PWD" "$PWD" --ro-bind /workspace/.cairn-p1 /workspace/.cairn-p1 \
    --tmpfs /usr/local/bin --ro-bind "$node" /usr/local/bin/node \
    --ro-bind /usr/local/bin/git /usr/local/bin/git --ro-bind /usr/local/bin/docker /usr/local/bin/docker \
    -- env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/tmp LANG=C.UTF-8 \
    .venv/bin/python -B -m pytest -qs -p no:cacheprovider --tb=short "${tests[@]}" >"$out/out.log" 2>&1
echo SUCCESS >>"$out/out.log"
echo "Isolated checks passed."
