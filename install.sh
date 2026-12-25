#!/usr/bin/env bash
set -euo pipefail

# Cross-platform installer for wish-scout v1.1 (macOS & Linux)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_SRC="${SCRIPT_DIR}/skills/wish-scout"
SKILL_NAME="wish-scout"

TARGET="all"
CUSTOM_DIR=""
DRY_RUN=0
UNINSTALL=0

usage() {
  cat <<'EOF'
wish-scout v1.1 installer

Usage:
  ./install.sh [options]

Options:
  --target <all|claude|codex|custom>  Target agent skills directory (default: all -> claude + codex)
  --dir <path>                        Custom skills directory (required when --target custom)
  --uninstall                         Remove installed symlink(s)
  --dry-run                           Print actions without modifying filesystem
  -h, --help                          Show this help message

Examples:
  ./install.sh --target all
  ./install.sh --target claude
  ./install.sh --target codex
  ./install.sh --target custom --dir ~/.antigravity/skills
EOF
}

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      [[ $# -ge 2 ]] || die "--target requires an argument"
      TARGET="$2"
      shift 2
      ;;
    --dir)
      [[ $# -ge 2 ]] || die "--dir requires an argument"
      CUSTOM_DIR="$2"
      shift 2
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown option: $1 (run --help for usage)"
      ;;
  esac
done

[[ -d "$SKILL_SRC" ]] || die "Skill source directory not found: ${SKILL_SRC}"

USER_HOME="${HOME:-}"
if [[ -z "$USER_HOME" && "$TARGET" != "custom" ]]; then
  USER_HOME="$(if cd ~ 2>/dev/null; then pwd; fi)"
  [[ -n "$USER_HOME" ]] || die "HOME is not set; please set HOME or use --target custom --dir <path>"
fi

TARGETS=()
case "$TARGET" in
  all)
    TARGETS+=("${USER_HOME}/.claude/skills")
    TARGETS+=("${CODEX_HOME:-${USER_HOME}/.codex}/skills")
    ;;
  claude)
    TARGETS+=("${USER_HOME}/.claude/skills")
    ;;
  codex)
    TARGETS+=("${CODEX_HOME:-${USER_HOME}/.codex}/skills")
    ;;
  custom)
    [[ -n "$CUSTOM_DIR" ]] || die "--dir is required when --target custom"
    TARGETS+=("$CUSTOM_DIR")
    ;;
  *)
    die "Invalid --target: ${TARGET} (expected: all | claude | codex | custom)"
    ;;
esac

if [[ "$UNINSTALL" -eq 1 ]]; then
  for dir in "${TARGETS[@]}"; do
    dest="${dir}/${SKILL_NAME}"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      log "[dry-run] rm -f ${dest}"
    elif [[ -L "$dest" ]]; then
      rm -f "$dest"
      log "Removed symlink: ${dest}"
    elif [[ -e "$dest" ]]; then
      log "Skipped non-symlink path (remove manually if intended): ${dest}"
    else
      log "Not installed: ${dest}"
    fi
  done
  exit 0
fi

if [[ "$DRY_RUN" -eq 0 ]]; then
  chmod +x "${SKILL_SRC}/cli/scout.py"
fi

for dir in "${TARGETS[@]}"; do
  dest="${dir}/${SKILL_NAME}"
  if [[ -e "$dest" && ! -L "$dest" ]]; then
    die "Target path exists and is not a symlink: ${dest} (move or remove it manually before reinstalling)"
  fi
  if [[ "$DRY_RUN" -eq 1 ]]; then
    log "[dry-run] mkdir -p ${dir}"
    log "[dry-run] ln -sfn ${SKILL_SRC} ${dest}"
  else
    mkdir -p "$dir"
    ln -sfn "$SKILL_SRC" "$dest"
    log "Installed: ${dest} -> ${SKILL_SRC}"
  fi
done

log ""
log "Environment check:"
if command -v python3 >/dev/null 2>&1 && python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" 2>/dev/null; then
  py_ver="$(python3 --version 2>&1)"
  log "  [ok] ${py_ver} (stdlib only)"
else
  log "  [missing] python3 >= 3.9 (required for cli/scout.py)"
fi

if command -v rg >/dev/null 2>&1; then
  log "  [ok] rg (fast local_repo search)"
else
  log "  [optional] rg not found (falls back to git grep inside git repos)"
fi

if [[ -n "${GITHUB_TOKEN:-}" ]] || (command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1); then
  log "  [ok] GitHub auth detected (5,000 req/h API quota)"
else
  log "  [optional] No GITHUB_TOKEN / gh auth detected (run 'gh auth login' for higher GitHub search quota)"
fi

log ""
log "Next step:"
log "  1. Check or configure optional sidecar decision model:"
log "     python3 \"${SKILL_SRC}/cli/scout.py\" sidecar-status"
log "     (see skills/wish-scout/references/sidecar-protocol.md)"
log "  2. Optionally add zero-key MCPs (exa, context7, deepwiki, grep)"
