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
2. **30 Lean CLI Channels (`G0–G5`), `discover`/`verify` Phases & `D1/D2/D3` Depth Tiers**:
   - **G0 (Local & Private)**: safe `rg` / `git grep` over the current repo (opt-in `--include-history` for `.scout/`) + opt-in multi-dir `private_kb` (`SCOUT_PRIVATE_KB_DIRS`, requires explicit `--enable-private`).
   - **G1 (Open Source & Registries)**: GitHub `gh-evergreen`, `gh-nextgen`, `gh-topics` (`--topics` / `--seed-repos`), opt-in `awesome-list` & `awesome-diff` (recent commit leads), `npm`, `crates`, `ecosystems` (`verify`).
   - **G2 (Product Alternatives & Trends)**: `selfh.st` software directory, `Show HN` (`--hn-sort`), and opt-in query-filtered `lobsters`.
   - **G3 (AI / MCP / Skill / Model Ecosystem)**: independent parallel IDs — Official `mcp-registry` (`version=latest`), zero-key `clawhub`, `hf-models`, `hf-datasets`, opt-in `hf-spaces`, `hf-papers` (`/api/papers/search` + date mode `daily_papers`), `modelscope-models`, `modelscope-datasets`, `modelscope-mcp`.
   - **G4 (Pitfalls & Supply Chain, `verify` phase / `D2–D3`)**: multi-repo `gh-pitfalls` (`--pitfall-state all|open|closed`), candidate-targeted `hn-pitfalls` (with pitfall modifiers & quote stripping), `gh-inspect` (4D health + root manifest), multi-package `deps` (`deps.dev v3 + ecosyste.ms + OSV.dev`), `scorecard`, `eol`.
   - **G5 (Docs & Academic)**: `arxiv` (`discover`, relaxed-query fallback), `context7` v2 (`verify`, isolated `docs` bucket, optional `CONTEXT7_API_KEY`).
   - **Lazy-Loaded Recipe Layer ([`references/channel-recipes.md`](skills/wish-scout/references/channel-recipes.md))**: paid searchers & readers (`Exa`, `Tavily`, `Brave`, `Jina Reader`, `Firecrawl` with mutual-exclusion slots), container/OS registries (`Docker Hub`, `GHCR`, `Homebrew`, `Winget`), `/llms.txt`, `DeepWiki MCP`, `Grep.app MCP`, aggregators/radars (`OpenAlternative`, `CNCF Landscape`, `ThoughtWorks Tech Radar`, `Star History`, `Product Hunt`, `AIToolnet`), forums (`Reddit`, `V2EX`, engineering blogs), benchmarks (`SWE-bench`, `LMArena`, `Artificial Analysis`, `TechEmpower`, `ClickBench`), and specs (`IETF RFC`, `W3C`, `TC39`, `PEP`, `Rust RFCs`, `OpenAPI`, `MCP`, `agentskills.io`).
3. **Dynamic Signal Routing, Credential Preflight & Hesitation Zone**:
   - Multi-label `--signals` with `plan` / `preflight` surfaces missing API keys (`Tier A` required / `Tier B` private consent / `Tier C` optional quota) and up to 4 `borderline_channels` in a **single confirmation card** before fetching — offering configure, skip once, or permanently disable (`channel-prefs --disable <id>` saved to `~/.config/wish-scout/preferences.json`, `0600`). `D1` never blocks on an unconfigured sidecar.
4. **Breadth-First Denoising, Compact Output & Sub-Agent Isolation**:
   - Channel-aware L0 cleaning + CJK 2-gram tokenization + canonical cross-channel deduplication + Okapi **BM25 + RRF + MMR** diversity reranking.
   - `--format compact` renders a single-line index envelope while keeping full JSON archived on disk for targeted `inspect --ids ...`; `ingest-external` screens MCP/web/sub-agent snippets into the `verify` closure; `SKILL.md` defines host-agnostic sub-agent delegation with tiered model recommendations.
5. **Pluggable Multi-Protocol Sidecar & 5-Way Decision Card** (**`typesafe` Jev System One** / `openai` / `anthropic` / `custom`) — runs P0 prompt-injection screening, bucketed reranking, early-stop gap routing, and claim/hard-constraint verification; strictly reports `found / confirmed-zero / none-found / unavailable / disabled / unauthorized` and stops after outputting an `ADOPT / COMPOSE / ADAPT / BUILD / PIVOT-KILL` card until human confirmation.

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

3. **Optional MCPs & keyed recipe channels:** See [`skills/wish-scout/references/channel-recipes.md`](skills/wish-scout/references/channel-recipes.md) (run `preflight` to check only channels matched to your query; mutually exclusive search/reader slots avoid duplicate prompts).

---

## CLI Quick Reference

```bash
# List G0-G5 CLI channels (+ optional recipe catalog)
python3 skills/wish-scout/cli/scout.py list-channels --include-recipes

# Dry-run routing plan (core, borderline hesitation zone, recipe sections & preflight)
python3 skills/wish-scout/cli/scout.py plan \
  --goal "Rust embedded full-text search with Chinese tokenization" \
  --query "rust embedded full text search" \
  --intent code_lib --stack rust --depth D2 --host-search

# Pass 1: breadth-first discover with compact stdout
python3 skills/wish-scout/cli/scout.py collect \
  --phase discover --format compact \
  --goal "Rust embedded full-text search with Chinese tokenization" \
  --query "rust embedded full text search" \
  --intent code_lib --stack rust --depth D2 \
  --constraints "MIT/Apache-2.0" "No external daemon"

# Pass 2: targeted verify on shortlisted candidates (multi-repo + multi-package)
python3 skills/wish-scout/cli/scout.py collect \
  --phase verify --format compact \
  --goal "Rust embedded full-text search" \
  --query "tantivy meilisearch" \
  --intent code_lib --depth D2 \
  --target-repos quickwit-oss/tantivy meilisearch/meilisearch \
  --packages cargo:tantivy@0.22.0

# Drill down into full archived excerpts, ingest MCP/web evidence, or manage opt-outs
python3 skills/wish-scout/cli/scout.py inspect --batch /tmp/wish-scout/raw/<run>/collect_batch.json --ids ev_gh_evergreen_1
python3 skills/wish-scout/cli/scout.py ingest-external --batch /tmp/wish-scout/raw/<run>/collect_batch.json --input /tmp/ext.json
python3 skills/wish-scout/cli/scout.py channel-prefs --disable product-hunt tavily
```

---

## Validation

See [`examples/decision-card.example.md`](examples/decision-card.example.md) for a complete 5-way decision card example.

```bash
./tests/validate.sh
```
