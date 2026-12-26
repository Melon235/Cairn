#!/usr/bin/env bash
# Manual Codex Cloud setup and offline checks. No provider or paid entry point.
set +x
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
mode=${1:-help}
usage() {
    echo 'Usage: bash cloud/codex/run.sh {setup|setup-host|public|doctor|smoke|interface|yard|offline|rehearse|controls}'
}
case "$mode" in
    help|-h|--help) usage; exit 0 ;;
    setup|setup-host|public|doctor|smoke|interface|yard|offline|rehearse|controls) ;;
    *) usage >&2; exit 2 ;;
esac
[[ $# == 1 ]] || { usage >&2; exit 2; }
if [[ -n ${GITHUB_ACTIONS:-} || -n ${WSL_DISTRO_NAME:-} ]] ||
        grep -qi microsoft /proc/sys/kernel/osrelease; then
    echo 'Run manually in the Cairn Codex Cloud environment.' >&2
    exit 2
fi
[[ -f cloud/codex/package-lock.json && -f uv.lock ]] || exit 2
unset DEEPSEEK_API_KEY DEEPSEEK_BASE_URL DSH_HOME NODE_OPTIONS NODE_PATH CAIRN_DSN \
    CAIRN_CONFIG CAIRN_SYNTHETIC_SPEC CAIRN_REQUEST_SPEC YARD_SPEC PYTHONPATH PYTHONHOME \
    PYTHONOPTIMIZE PYTEST_ADDOPTS MAKEFLAGS MFLAGS MAKEFILES VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
export PYTHONDONTWRITEBYTECODE=1 GIT_TERMINAL_PROMPT=0
lock=$(sha256sum cloud/codex/package-lock.json | cut -d' ' -f1)
tools="$HOME/.cache/cairn-codex"
host="$tools/$lock"
python=.venv/bin/python

if [[ $mode == setup || $mode == setup-host ]]; then
    mkdir -p "$tools"
    uv_bin=uv
    if [[ $(uv --version 2>/dev/null || true) != 'uv 0.12.8' ]]; then
        uv_bin="$tools/uv-0.12.8/bin/uv"
        if [[ ! -x $uv_bin ]]; then
            python3 -m venv "$tools/uv-0.12.8"
            "$tools/uv-0.12.8/bin/python" -Im pip install --disable-pip-version-check uv==0.12.8
        fi
    fi
    "$uv_bin" sync --frozen --python 3.11.16
    node -e 'if (Number(process.versions.node.split(".")[0]) < 22) {
        console.error("Public replay requires Node >=22.")
        process.exit(1)
    }'
    if [[ $mode == setup-host ]]; then
        # The dsh subprocess deliberately gets a minimal system PATH.
        PATH=/usr/local/bin:/usr/bin:/bin node -e '
          const [major,minor]=process.versions.node.split(".").map(Number)
          if (major < 24 || (major === 24 && minor < 9)) {
            console.error("The pinned dsh package requires Node >=24.9.0 on the host PATH.")
            process.exit(1)
          }'
        if [[ ! -x $host/node_modules/.bin/dsh ]]; then
            temp=$(mktemp -d "$tools/npm.XXXXXXXX")
            cp cloud/codex/package{,-lock}.json "$temp/"
            (cd "$temp" && npm ci --ignore-scripts --no-audit --no-fund)
            test -x "$temp/node_modules/.bin/dsh"
            mv -T "$temp" "$host"
        fi
    fi
    echo 'Dependencies prepared. Run public or doctor separately.'
    exit 0
fi

[[ -x $python ]] || { echo 'Run setup first.' >&2; exit 1; }
dsh=${DSH_BIN:-"$host/node_modules/.bin/dsh"}
box=${CAIRN_BWRAP:-/usr/bin/bwrap}
# Test with a fresh home. The test process never inherits vault or provider variables.
if [[ -d /run/cairn-report ]]; then
    out=/run/cairn-report
    [[ -O $out && ! -L $out && $(stat -c %a "$out") == 700 ]]
    exec >"$out/controller.log" 2>&1
else
    out=$(mktemp -d /tmp/cairn-cloud.XXXXXXXX)
    echo "Private diagnostic directory: $out"
fi
test_home=$(mktemp -d /tmp/cairn-home.XXXXXXXX)
clean=(env -i HOME="$test_home" PATH="$PATH" LANG=C.UTF-8 GIT_TERMINAL_PROMPT=0
       RUFF_CACHE_DIR="$test_home/ruff" MYPY_CACHE_DIR="$test_home/mypy"
       PYTEST_ADDOPTS="-o cache_dir=$test_home/pytest"
       PYTHONDONTWRITEBYTECODE=1 GIT_NO_LAZY_FETCH=1 NO_COLOR=1)
if [[ $mode == public ]]; then
    exec "${clean[@]}" make -j1 verify-dsh-public
fi
if [[ -n ${DOCKER_CONTEXT:-} && $DOCKER_CONTEXT != default ]] ||
        [[ -n ${DOCKER_HOST:-} && $DOCKER_HOST != unix:///* ]]; then
    echo 'Use the default local Docker context or set a local Unix socket in DOCKER_HOST.' >&2
    exit 1
fi
if [[ -n ${DOCKER_HOST:-} ]]; then
    clean+=(DOCKER_HOST="$DOCKER_HOST")
fi
clean+=(DSH_BIN="$dsh" CAIRN_DSH_TEST_BIN="$dsh" CAIRN_BWRAP="$box")
preflight=$mode
if [[ $mode == smoke || $mode == rehearse || $mode == controls ]]; then preflight=doctor; fi
"${clean[@]}" "$python" -IB cloud/codex/doctor.py "$preflight"
case "$mode" in
    doctor) exit 0 ;;
    smoke) "${clean[@]}" bash evaluation/development/flash/check.sh .venv/bin smoke ;;
    rehearse|controls)
        test -d /run/cairn-pg
        "${clean[@]}" bash evaluation/development/flash/check.sh .venv/bin "$mode" >"$out/$mode.log" 2>&1
        ;;
    interface|yard)
        "${clean[@]}" make -j1 "verify-dsh-$mode" >"$out/$mode.log" 2>&1
        ;;
    offline)
        "${clean[@]}" make -j1 verify-dsh-offline >"$out/checks.log" 2>&1
        "${clean[@]}" "$python" -B -m pytest -qs \
            tests/unit/test_claim_dependencies.py tests/unit/test_claim_review.py \
            >"$out/facts.log" 2>&1
        "${clean[@]}" "$python" -IB evaluation/development/flash/audit.py \
            --full-run "$out/checks.log" "$out/facts.log" >"$out/audit.json"
        ;;
esac
echo "$mode passed. Keep raw logs private. Paid evaluation remains disabled."
