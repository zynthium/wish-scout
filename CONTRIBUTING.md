# Contributing to `wish-scout`

Contributions are welcome—especially collector fixes, new zero-key channels, sidecar middleware improvements, and realistic evaluation cases in `evals/evals.json`.

## Ground Rules

1. **Keep the Skill Thin**: `skills/wish-scout/SKILL.md` should stay concise and focused on pre-coding discovery and the 5-way Stop Boundary (`ADOPT`, `COMPOSE`, `ADAPT`, `BUILD`, `PIVOT-KILL`). Put routing and protocol specs in `skills/wish-scout/references/`.
2. **Python 3.9+ Stdlib Portability**: All code under `skills/wish-scout/cli/` must start with `from __future__ import annotations`, depend only on the Python standard library, and remain compatible with Python 3.9+ on both macOS and Linux (avoid runtime `X | Y` unions in `isinstance()` and `match/case`).
3. **Never Pollute Workspaces or Leak Secrets**:
   - Raw run artifacts and caches must default to system temp / XDG cache directories, never `.scout/` inside the target business repository.
   - Auth tokens must stay strictly host-scoped (e.g., `GITHUB_TOKEN` only sent to `https://api.github.com/*`, `CONTEXT7_API_KEY` only to `https://context7.com/api/*`).
   - Sidecar config (`~/.config/wish-scout/sidecar.json`) is stored with `0600` permissions and `api_key` must never be echoed in CLI output or reports.
4. **Six-State Honesty**: Never conflate HTTP `403`/`429`/`404` search errors or HTML challenge pages with `confirmed-zero`.

## Running Validation Locally

Before opening a pull request, run:

```bash
./tests/validate.sh
```

This runs Python byte-compilation (`compileall`), CLI smoke tests, `install.sh` dry-run checks, `evals.json` and `SKILL.md` validation, optional `shellcheck`, and the full offline `unittest` suite under `tests/`. Real agent calls via `tools/run_evals.py` remain opt-in (see [`tools/README.md`](tools/README.md)).
