#!/usr/bin/env bash
set -uo pipefail

# Automated validation suite for wish-scout v1.0 repository (local & CI)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_DIR="${ROOT_DIR}/skills/wish-scout"
SCOUT_PY="${SKILL_DIR}/cli/scout.py"
INSTALL_SH="${ROOT_DIR}/install.sh"
EVALS_JSON="${ROOT_DIR}/evals/evals.json"

FAIL=0
pass() { printf '[PASS] %s\n' "$*"; }
fail() { printf '[FAIL] %s\n' "$*" >&2; FAIL=1; }

# 1. Required files exist
required_files=(
  "README.md"
  "README_zh.md"
  "LICENSE"
  "CHANGELOG.md"
  "CONTRIBUTING.md"
  "install.sh"
  "skills/wish-scout/SKILL.md"
  "skills/wish-scout/references/channel-routing.yaml"
  "skills/wish-scout/references/channel-recipes.md"
  "skills/wish-scout/references/decision-card-template.md"
  "skills/wish-scout/references/sidecar-protocol.md"
  "skills/wish-scout/cli/scout.py"
  "skills/wish-scout/cli/config.py"
  "skills/wish-scout/cli/routing.py"
  "skills/wish-scout/cli/schemas.py"
  "skills/wish-scout/cli/collectors/base.py"
  "skills/wish-scout/cli/collectors/local_repo.py"
  "skills/wish-scout/cli/collectors/github.py"
  "skills/wish-scout/cli/collectors/registries.py"
  "skills/wish-scout/cli/collectors/ecosystem_ai.py"
  "skills/wish-scout/cli/collectors/academic_docs.py"
  "skills/wish-scout/cli/middleware/decision_client.py"
  "skills/wish-scout/cli/middleware/safety_screen.py"
  "skills/wish-scout/cli/middleware/bucket_rerank.py"
  "skills/wish-scout/cli/middleware/stop_router.py"
  "skills/wish-scout/cli/middleware/claim_verifier.py"
  "skills/wish-scout/cli/middleware/formatting.py"
  "skills/wish-scout/cli/middleware/pipeline.py"
  "skills/wish-scout/cli/middleware/text_utils.py"
  "skills/wish-scout/cli/storage/cache.py"
  "skills/wish-scout/cli/storage/raw_archive.py"
  "tools/run_evals.py"
  "tools/codex_eval_adapter.py"
  "tools/README.md"
  "tests/test_evals.py"
  "tests/test_routing_and_config.py"
  "tests/test_collectors.py"
  "tests/test_middleware_and_sidecar.py"
  "tests/fixtures/sample_collect_batch.json"
  "tests/fixtures/sample_decision_card.json"
  "examples/decision-card.example.md"
  "evals/evals.json"
)
missing=0
for f in "${required_files[@]}"; do
  if [[ ! -e "${ROOT_DIR}/${f}" ]]; then
    fail "Missing required file: ${f}"
    missing=1
  fi
done
[[ "$missing" -eq 0 ]] && pass "All required repository files present"

# 2. Bash syntax & optional shellcheck
for sh_file in "$INSTALL_SH" "${ROOT_DIR}/tests/validate.sh"; do
  if bash -n "$sh_file"; then
    pass "bash -n: ${sh_file#"${ROOT_DIR}"/}"
  else
    fail "bash -n failed: ${sh_file}"
  fi
done

if command -v shellcheck >/dev/null 2>&1; then
  if shellcheck "$INSTALL_SH" "${ROOT_DIR}/tests/validate.sh"; then
    pass "shellcheck: all scripts clean"
  else
    fail "shellcheck reported warnings/errors"
  fi
else
  printf '[SKIP] shellcheck not installed locally\n'
fi

# 3. Executable bit checks
for exe in "$SCOUT_PY" "$INSTALL_SH"; do
  if [[ -x "$exe" ]]; then
    pass "executable bit set: ${exe#"${ROOT_DIR}"/}"
  else
    fail "executable bit missing: ${exe#"${ROOT_DIR}"/}"
  fi
done

# 4. Python 3.9+ byte-compilation & CLI smoke tests
if command -v python3 >/dev/null 2>&1; then
  if PYTHONDONTWRITEBYTECODE=1 python3 -m compileall -q "${SKILL_DIR}/cli"; then
    pass "Python compileall clean"
  else
    fail "Python compileall failed"
  fi

  smoke_ok=1
  if ! python3 "$SCOUT_PY" --help >/dev/null 2>&1; then
    fail "scout.py --help failed"
    smoke_ok=0
  fi
  if ! python3 "$SCOUT_PY" list-channels | python3 -c "import json,sys; d=json.load(sys.stdin); assert len(d)>=20" 2>/dev/null; then
    fail "scout.py list-channels smoke failed"
    smoke_ok=0
  fi
  if ! python3 "$SCOUT_PY" sidecar-status | python3 -c "import json,sys; d=json.load(sys.stdin); assert 'configured' in d and 'api_key' not in d" 2>/dev/null; then
    fail "scout.py sidecar-status smoke failed"
    smoke_ok=0
  fi
  python3 "$SCOUT_PY" "__unknown_cmd__" >/dev/null 2>&1
  rc_bad=$?
  if [[ "$rc_bad" -ne 2 ]]; then
    fail "scout.py unknown command expected exit 2, got ${rc_bad}"
    smoke_ok=0
  fi
  [[ "$smoke_ok" -eq 1 ]] && pass "scout.py CLI smoke tests"
else
  fail "Python 3.9+ required for wish-scout v1.0"
fi

# 5. install.sh --help & --dry-run smoke tests
if /bin/bash "$INSTALL_SH" --help >/dev/null 2>&1 && \
   HOME="${HOME:-/tmp/wish-scout-test-home}" /bin/bash "$INSTALL_SH" --target all --dry-run >/dev/null 2>&1 && \
   /bin/bash "$INSTALL_SH" --target custom --dir /tmp/wish-scout-test --dry-run >/dev/null 2>&1; then
  pass "install.sh --help & --dry-run smoke tests"
else
  fail "install.sh smoke tests failed"
fi

# 6. evals.json JSON validation
if command -v python3 >/dev/null 2>&1; then
  if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert d['skill_name']=='wish-scout' and d['version']=='1.0' and len(d['evals'])>=6" "$EVALS_JSON"; then
    pass "evals.json valid (v1.0)"
  else
    fail "evals.json failed v1.0 schema check"
  fi
fi

# 7. Frontmatter sanity check on SKILL.md
if grep -qx -- "---" <<<"$(head -n 1 "${SKILL_DIR}/SKILL.md")" && \
   grep -q "^name: wish-scout$" "${SKILL_DIR}/SKILL.md" && \
   grep -q "^description: " "${SKILL_DIR}/SKILL.md" && \
   grep -q "^compatibility: " "${SKILL_DIR}/SKILL.md"; then
  pass "SKILL.md frontmatter valid"
else
  fail "SKILL.md frontmatter missing required fields"
fi

# 8. Offline unit & evaluation-pipeline tests
if command -v python3 >/dev/null 2>&1; then
  if PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "${ROOT_DIR}/tests" -p 'test_*.py'; then
    pass "Offline CLI, collector, middleware, and eval regression tests"
  else
    fail "Offline unittest suite failed"
  fi
fi

if [[ "$FAIL" -ne 0 ]]; then
  printf '\nValidation FAILED.\n' >&2
  exit 1
fi
printf '\nAll validations PASSED.\n'
