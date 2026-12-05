#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TEMPLATE_DIR="$REPO_ROOT/templates/ts-js"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--force] <target-project-dir>

Installs the TS/JS Vibecode Harness adapter (AGENTS.md + scripts/verify.sh)
into <target-project-dir>. Existing files are skipped unless --force is passed.
EOF
}

FORCE=0
TARGET_DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --force)
      FORCE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [ -n "$TARGET_DIR" ]; then
        echo "Unexpected extra argument: $1" >&2
        usage >&2
        exit 1
      fi
      TARGET_DIR="$1"
      shift
      ;;
  esac
done

if [ -z "$TARGET_DIR" ]; then
  usage >&2
  exit 1
fi

if [ ! -d "$TARGET_DIR" ]; then
  echo "❌ Target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

TARGET_DIR="$(cd "$TARGET_DIR" && pwd)"
mkdir -p "$TARGET_DIR/scripts"

copy_template() {
  local src="$1"
  local dst="$2"
  local mode="$3"

  if [ -e "$dst" ] && [ "$FORCE" -ne 1 ]; then
    echo "⚠️  Skipped existing file (pass --force to overwrite): $dst"
    return 0
  fi

  cp "$src" "$dst"
  chmod "$mode" "$dst"
  echo "✅ Installed: $dst"
}

copy_template "$TEMPLATE_DIR/AGENTS.md" "$TARGET_DIR/AGENTS.md" 644
copy_template "$TEMPLATE_DIR/scripts/verify.sh" "$TARGET_DIR/scripts/verify.sh" 755

cat <<EOF

Next steps in $TARGET_DIR:
  1. Edit AGENTS.md to fill in your stack, key directories, and repo rules.
  2. Test backpressure locally:
       cd "$TARGET_DIR" && ./scripts/verify.sh
EOF
