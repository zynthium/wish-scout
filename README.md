# wish-scout

**Pre-coding multi-channel discovery, 4D repository health & pitfall inspection, pluggable sidecar middleware, and 5-way decision cards for AI coding agents.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Agent Skills Spec](https://img.shields.io/badge/Agent%20Skills-SKILL.md-green.svg)](skills/wish-scout/SKILL.md)
[![Version](https://img.shields.io/badge/version-v1.0.0-orange.svg)](CHANGELOG.md)

English | [简体中文](README_zh.md)

---

## Why `wish-scout`?

`wish-scout` acts as a **lean, zero-collision pre-coding reconnaissance radar** upstream of your preferred specification/planning workflow (`grill-me`, `superpowers`, `gstack`, `/to-spec`, etc.):

1. **Zero-dependency Python 3.9+ concurrent CLI** ([`skills/wish-scout/cli/scout.py`](skills/wish-scout/cli/scout.py)) — pure standard library, runs cross-platform without `jq` or Bash dependency friction, and archives raw responses in your system temp directory (never polluting your workspace with `.scout/`).
2. **Orthogonal `G0–G5` Channel Groups & `D1/D2/D3` Depth Tiers**:
   - **G0 (Local & Private)**: safe `rg` / `git grep` over the current repo + opt-in `private_kb` (disabled by default; requires explicit `--enable-private`).
   - **G1 (Open Source & Registries)**: GitHub `gh-evergreen` & `gh-nextgen`, seed-chaining `gh-topics`, `awesome-list` (opt-in cached Markdown extraction), `npm`, `crates`, `ecosystems`.
   - **G2 (Product Alternatives & Launches)**: `selfh.st` software directory, `Show HN`.
   - **G3 (AI / Agent Ecosystem)**: Official `MCP Registry` (`version=latest`), `Hugging Face` (`models/datasets/spaces/papers`), `ModelScope` OpenAPI v1 (`models/datasets/mcp`).
   - **G4 (Pitfalls & Supply Chain, `D2/D3`)**: multi-repo concurrent `gh-pitfalls`, `gh-inspect` (4D health: Maintenance, Adoption/Releases, Bus Factor, Docs & Manifest), `hn-pitfalls`, `deps.dev v3 + ecosyste.ms + OSV.dev`, `OpenSSF Scorecard`, `endoflife.date v1`, and opt-in `lobsters`.
   - **G5 (Docs & Academic)**: `arXiv`, `Context7 v2` (`libs/search` + `context` docs).
3. **Pluggable Multi-Protocol Sidecar Decision Model** (**`typesafe` Jev System One** / `openai` / `anthropic` / `custom`) — runs P0 prompt-injection screening, bucketed reranking, early-stop gap routing, and claim verification; always prompts the user to configure (`protocol`, `api_base`, `model`, `api_key`) or skip to built-in fallback before connecting.
4. **6-State Honesty & 5-Way Decision Card** — strictly separates `found`, `confirmed-zero`, `none-found`, `unavailable`, `disabled`, and `unauthorized`, and stops after presenting an `ADOPT / COMPOSE / ADAPT / BUILD / PIVOT-KILL` decision card until human confirmation.

---

## Quick Start

### 1. Install the Skill

```bash
git clone https://github.com/zynthium/wish-scout.git ~/skills/wish-scout-repo
cd ~/skills/wish-scout-repo
./install.sh --target all
```

Or target a specific agent directory:

```bash
./install.sh --target claude
./install.sh --target codex
./install.sh --target custom --dir ~/.antigravity/skills
```

### 2. Optional Setup

1. **GitHub API quota (5,000 req/h vs anonymous limit):**
   Run `gh auth login` or export `GITHUB_TOKEN`. Credentials are strictly host-scoped to `https://api.github.com/*`.
2. **Sidecar decision model (optional; prompts before connecting if unconfigured):**
   See [`skills/wish-scout/references/sidecar-protocol.md`](skills/wish-scout/references/sidecar-protocol.md) or run:

```bash
python3 skills/wish-scout/cli/scout.py sidecar-status
printf '%s' "$TYPESAFE_API_KEY" | python3 skills/wish-scout/cli/scout.py sidecar-configure \
  --protocol typesafe \
  --api-base https://api.typesafe.ai/v1 \
  --model jev-latest \
  --api-key-stdin \
  --test
```

3. **Zero-key MCPs (optional complement for deep code/web search):** Exa, Context7, DeepWiki, Grep.app.

---

## CLI Quick Reference

```bash
# List G0-G5 channels
python3 skills/wish-scout/cli/scout.py list-channels

# Check GitHub quota
python3 skills/wish-scout/cli/scout.py rate-limit

# Run concurrent D2 discovery + multi-repo 4D health inspection
python3 skills/wish-scout/cli/scout.py collect \
  --goal "Rust embedded full-text search with Chinese tokenization" \
  --query "rust embedded full text search" \
  --intent code_lib \
  --stack rust \
  --depth D2 \
  --target-repos quickwit-oss/tantivy meilisearch/meilisearch \
  --package tantivy \
  --constraints "MIT/Apache-2.0" "No external daemon"
```

---

## Validation

See [`examples/decision-card.example.md`](examples/decision-card.example.md) for a complete 5-way decision card example.

```bash
./tests/validate.sh
```
