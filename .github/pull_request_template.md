## Summary

## Checklist
- [ ] Ran `./tests/validate.sh` locally and all checks pass
- [ ] Kept `skills/wish-scout/SKILL.md` concise (routing, templates, and protocols live in `skills/wish-scout/references/`)
- [ ] Preserved canonical 5-way verdicts (`ADOPT` / `COMPOSE` / `ADAPT` / `BUILD` / `PIVOT-KILL`) and 6-state honesty (`found` / `confirmed-zero` / `none-found` / `unavailable` / `disabled` / `unauthorized`)
- [ ] All code under `skills/wish-scout/cli/` remains Python 3.9+ stdlib-only and portable across macOS and Linux
- [ ] Confirmed zero `.scout/` CWD pollution and zero raw API key/token exposure
