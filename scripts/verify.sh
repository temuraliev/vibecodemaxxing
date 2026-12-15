#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
# Hundreds of CLI subprocesses import the same hooks. Reuse bytecode only within this
# run, check source hashes on import, and leave the checkout and caller's cache alone.
if [[ -f plugins/vibecode-harness/hooks/verification.py ]]; then
    bytecode_dir="$(mktemp -d)"
    bytecode_dir="$(cd "$bytecode_dir" && pwd -P)"
    trap 'rm -rf -- "$bytecode_dir"' EXIT
    export PYTHONPYCACHEPREFIX="$bytecode_dir"
    env -u PYTHONDONTWRITEBYTECODE python3 - <<'PY'
import multiprocessing.pool
import py_compile
import sys
import unittest
from pathlib import Path

hooks = Path("plugins/vibecode-harness/hooks").resolve()
for module in hooks.glob("*.py"):
    py_compile.compile(str(module), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
# A separate cache also hides the system's compiled standard library. Warm the common
# imports once before the test workers start with -B.
sys.path.insert(0, str(hooks))
import verification
import turn_state
PY
fi

# These checks have their own disposable repositories. Always collect both exit statuses.
env -u VIBECODE_JUNIT bash scripts/test-hooks.sh &
hooks_pid=$!
python_status=0
cd tests
# Start larger suites early. A late start for a long suite can exhaust the Stop budget.
find . -type f -name 'test*.py' -print0 | python3 -B -c '
import os
import sys

paths = filter(None, sys.stdin.buffer.read().split(b"\0"))
for path in sorted(paths, key=lambda p: (-os.path.getsize(p), p)):
    sys.stdout.buffer.write(path + b"\0")
' | if [[ -n "${VIBECODE_JUNIT:-}" ]]; then
    python3 -B ../scripts/unittest-report.py
else
    xargs -0 -n 1 -P 7 python3 -B -m unittest -v
fi || python_status=$?
wait "$hooks_pid"
exit "$python_status"
