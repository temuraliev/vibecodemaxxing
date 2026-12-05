#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<EOF
Usage: $(basename "$0") --repo <path> --spec <path> [options]

Thin Level-2 orchestrator: runs a headless coding agent inside an isolated
git worktree, verifies deterministically via ./scripts/verify.sh, retries with
fresh context + trimmed errors, and stops on repeated identical failures.

Options:
  --repo <path>          Path to target git repository (required)
  --spec <path>          Path to SPEC.md or task prompt file (required)
  --branch <name>        Branch name (default: harness/<timestamp>)
  --max-retries <n>      Max verification iterations (default: 4)
  --agent-cmd <cmd>      Headless agent command (or set HARNESS_AGENT_CMD).
                         Receives prompt via stdin; exports HARNESS_PROMPT_FILE
                         and HARNESS_WORKTREE. Supports {prompt_file} token.
  --dry-run              Skip calling agent; only run ./scripts/verify.sh
  --keep-worktree        Keep worktree even after --dry-run
  -h, --help             Show this help
EOF
}

REPO=""
SPEC=""
BRANCH="harness/$(date +%Y%m%d-%H%M%S)"
MAX_RETRIES=4
AGENT_CMD="${HARNESS_AGENT_CMD:-}"
DRY_RUN=0
KEEP_WORKTREE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="${2:-}"; shift 2 ;;
    --spec) SPEC="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-}"; shift 2 ;;
    --max-retries) MAX_RETRIES="${2:-}"; shift 2 ;;
    --agent-cmd) AGENT_CMD="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --keep-worktree) KEEP_WORKTREE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [ -z "$REPO" ] || [ -z "$SPEC" ]; then
  usage >&2
  exit 1
fi

if [ ! -d "$REPO" ]; then
  echo "❌ Repository directory not found: $REPO" >&2
  exit 1
fi
REPO="$(cd "$REPO" && pwd)"

if ! git -C "$REPO" rev-parse --verify HEAD >/dev/null 2>&1; then
  echo "❌ $REPO is not a git repository with at least one commit." >&2
  exit 1
fi

if [ ! -f "$SPEC" ]; then
  echo "❌ Spec file not found: $SPEC" >&2
  exit 1
fi
SPEC="$(cd "$(dirname "$SPEC")" && pwd)/$(basename "$SPEC")"

if [ "$DRY_RUN" -ne 1 ] && [ -z "$AGENT_CMD" ]; then
  echo "❌ Missing --agent-cmd (or HARNESS_AGENT_CMD) and --dry-run is not set." >&2
  echo "   Example: --agent-cmd 'claude -p'  or  --agent-cmd 'codex exec -'" >&2
  exit 1
fi

SANITIZED_BRANCH="${BRANCH//\//-}"
WORKTREE_DIR="$REPO/.worktrees/$SANITIZED_BRANCH"
mkdir -p "$REPO/.worktrees"

if [ -e "$WORKTREE_DIR" ]; then
  echo "❌ Worktree path already exists: $WORKTREE_DIR" >&2
  exit 1
fi

echo "🌿 Creating isolated worktree: $WORKTREE_DIR (branch: $BRANCH)"
git -C "$REPO" worktree add -b "$BRANCH" "$WORKTREE_DIR" HEAD >/dev/null

TMP_DIR="$(mktemp -d)"
cleanup_tmp() {
  rm -rf "$TMP_DIR"
  if [ "$DRY_RUN" -eq 1 ] && [ "$KEEP_WORKTREE" -ne 1 ] && [ -d "$WORKTREE_DIR" ]; then
    git -C "$REPO" worktree remove --force "$WORKTREE_DIR" >/dev/null 2>&1 || true
    git -C "$REPO" branch -D "$BRANCH" >/dev/null 2>&1 || true
  fi
}
trap cleanup_tmp EXIT

PREV_HASH=""
LAST_ERR_FILE="$TMP_DIR/last_error.txt"
STATUS="FAILED"

for attempt in $(seq 1 "$MAX_RETRIES"); do
  echo ""
  echo "=== Iteration $attempt / $MAX_RETRIES ==="
  PROMPT_FILE="$TMP_DIR/prompt_${attempt}.md"

  {
    echo "You are working in an isolated git worktree: $WORKTREE_DIR"
    echo "Follow AGENTS.md and implement the specification below cleanly."
    echo ""
    echo "## Specification"
    cat "$SPEC"
    if [ "$attempt" -gt 1 ] && [ -f "$LAST_ERR_FILE" ]; then
      echo ""
      echo "## Previous Verification Failure (Fix This First)"
      cat "$LAST_ERR_FILE"
    fi
  } > "$PROMPT_FILE"

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "⏭️  Dry run: skipping agent execution."
  else
    RUN_CMD="${AGENT_CMD//\{prompt_file\}/$PROMPT_FILE}"
    echo "🤖 Running agent..."
    (
      cd "$WORKTREE_DIR"
      export HARNESS_PROMPT_FILE="$PROMPT_FILE"
      export HARNESS_WORKTREE="$WORKTREE_DIR"
      if [[ "$AGENT_CMD" == *"{prompt_file}"* ]]; then
        eval "$RUN_CMD"
      else
        eval "$RUN_CMD" < "$PROMPT_FILE"
      fi
    )
  fi

  if [ ! -x "$WORKTREE_DIR/scripts/verify.sh" ]; then
    echo "⚠️  No executable scripts/verify.sh in worktree — skipping verification check."
    STATUS="NO_VERIFY_SCRIPT"
    break
  fi

  VERIFY_LOG="$TMP_DIR/verify_${attempt}.log"
  if (cd "$WORKTREE_DIR" && ./scripts/verify.sh) >"$VERIFY_LOG" 2>&1; then
    echo "✅ scripts/verify.sh passed!"
    STATUS="PASSED"
    break
  else
    rc=$?
    tail -n 50 "$VERIFY_LOG" > "$LAST_ERR_FILE"
    ERR_HASH="$(shasum -a 256 "$LAST_ERR_FILE" | awk '{print $1}')"
    echo "❌ scripts/verify.sh failed (exit $rc). Tail:"
    cat "$LAST_ERR_FILE"

    if [ -n "$PREV_HASH" ] && [ "$ERR_HASH" = "$PREV_HASH" ]; then
      echo ""
      echo "🛑 Same error repeated twice — stopping to avoid burning tokens."
      STATUS="STUCK_DUPLICATE_ERROR"
      break
    fi
    PREV_HASH="$ERR_HASH"
  fi
done

echo ""
echo "================ HARNESS SUMMARY ================"
echo "Status:   $STATUS"
echo "Branch:   $BRANCH"
if [ "$DRY_RUN" -eq 1 ] && [ "$KEEP_WORKTREE" -ne 1 ]; then
  echo "Worktree: (dry-run temporary worktree will be cleaned up)"
else
  echo "Worktree: $WORKTREE_DIR"
  echo ""
  echo "Diff summary:"
  git -C "$WORKTREE_DIR" diff --stat || true
  echo ""
  echo "Cleanup when done:"
  echo "  git -C \"$REPO\" worktree remove \"$WORKTREE_DIR\""
fi

if [ "$STATUS" = "PASSED" ] || [ "$STATUS" = "NO_VERIFY_SCRIPT" ]; then
  exit 0
fi
exit 1
