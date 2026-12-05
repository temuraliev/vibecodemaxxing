#!/usr/bin/env bash
set -uo pipefail

# Prepend common macOS / Unix Node toolchain locations for non-interactive shells
for candidate in \
  "/opt/homebrew/bin" \
  "/usr/local/bin" \
  "$HOME/.volta/bin" \
  "$HOME/.bun/bin" \
  "$HOME/.local/share/fnm/aliases/default/bin" \
  "$HOME/.asdf/shims" \
  "$HOME/.local/share/mise/shims"
do
  if [ -d "$candidate" ] && [[ ":$PATH:" != *":$candidate:"* ]]; then
    PATH="$candidate:$PATH"
  fi
done

if [ -d "$HOME/.nvm/versions/node" ]; then
  latest_nvm="$(ls -1d "$HOME/.nvm/versions/node"/*/bin 2>/dev/null | sort -V | tail -n 1 || true)"
  if [ -n "$latest_nvm" ] && [[ ":$PATH:" != *":$latest_nvm:"* ]]; then
    PATH="$latest_nvm:$PATH"
  fi
fi
export PATH

if [ ! -f "package.json" ]; then
  echo "❌ package.json not found in $(pwd)"
  exit 1
fi

# Detect package manager from lockfiles
if [ -f "pnpm-lock.yaml" ] && command -v pnpm >/dev/null 2>&1; then
  PM="pnpm"
elif [ -f "yarn.lock" ] && command -v yarn >/dev/null 2>&1; then
  PM="yarn"
elif { [ -f "bun.lockb" ] || [ -f "bun.lock" ]; } && command -v bun >/dev/null 2>&1; then
  PM="bun"
elif command -v npm >/dev/null 2>&1; then
  PM="npm"
else
  echo "❌ No Node/JS package manager (pnpm/yarn/bun/npm) found in PATH."
  exit 1
fi

get_pkg_script() {
  local key="$1"
  /usr/bin/python3 - "$key" <<'PY'
import json, sys
key = sys.argv[1]
try:
    with open("package.json", "r", encoding="utf-8") as fh:
        data = json.load(fh)
    val = (data.get("scripts") or {}).get(key, "")
    if isinstance(val, str):
        sys.stdout.write(val)
except Exception:
    pass
PY
}

run_pm_script() {
  local script_name="$1"
  case "$PM" in
    pnpm) pnpm run "$script_name" ;;
    yarn) yarn "$script_name" ;;
    bun)  bun run "$script_name" ;;
    npm)  npm run "$script_name" ;;
  esac
}

run_exec() {
  case "$PM" in
    pnpm) pnpm exec "$@" ;;
    yarn) yarn "$@" ;;
    bun)  bunx "$@" ;;
    npm)  npx --no-install "$@" ;;
  esac
}

run_step() {
  local label="$1"
  shift
  local tmp_log
  tmp_log="$(mktemp)"
  if CI=true "$@" >"$tmp_log" 2>&1; then
    echo "✅ $label"
    rm -f "$tmp_log"
    return 0
  else
    local rc=$?
    echo "❌ FAILED: $label (exit $rc)"
    echo "--- Last 50 lines ---"
    tail -n 50 "$tmp_log"
    rm -f "$tmp_log"
    exit "$rc"
  fi
}

ran_any=0

# 1. Typecheck
typecheck_script="$(get_pkg_script typecheck)"
if [ -n "$typecheck_script" ]; then
  ran_any=1
  run_step "Typecheck ($PM run typecheck)" run_pm_script typecheck
elif [ -f "tsconfig.json" ]; then
  ran_any=1
  run_step "Typecheck (tsc --noEmit)" run_exec tsc --noEmit
fi

# 2. Lint
lint_script="$(get_pkg_script lint)"
if [ -n "$lint_script" ]; then
  ran_any=1
  run_step "Lint ($PM run lint)" run_pm_script lint
fi

# 3. Tests
test_script="$(get_pkg_script test)"
if [ -n "$test_script" ] && [[ "$test_script" != *"no test specified"* ]]; then
  ran_any=1
  run_step "Tests ($PM run test)" run_pm_script test
fi

# 4. Optional full build
if [ "${VERIFY_FULL:-0}" = "1" ]; then
  build_script="$(get_pkg_script build)"
  if [ -n "$build_script" ]; then
    ran_any=1
    run_step "Build ($PM run build)" run_pm_script build
  fi
fi

if [ "$ran_any" -eq 0 ]; then
  echo "⚠️  No typecheck/lint/test scripts or tsconfig.json detected in package.json."
else
  echo "🎉 Verification passed."
fi
