# Changelog

All notable changes to `wish-scout` are documented in this file.

## [Unreleased]

### Added
- **Dynamic Planning, Credential Preflight & Channel Preferences (`plan`, `preflight`, `channel-prefs`)**: multi-label `--signals` routing, `--phase discover|verify` separation, `Core` / `Borderline` hesitation-zone planning, masked Tier A/B/C credential checks with `web_search` and `page_reader` mutual-exclusion suppression, and `0600` persisted opt-outs (`~/.config/wish-scout/preferences.json`).
- **Independent AI Channels & Restored Zero-Key Collectors**: split `hf` into `hf-models`, `hf-datasets`, `hf-spaces`, `hf-papers` (switched keyword search to `huggingface.co/api/papers/search`, keeping `daily_papers` for `YYYY-MM-DD`) and `modelscope` into `modelscope-models`, `modelscope-datasets`, `modelscope-mcp`; restored `clawhub` (`G3`) and `awesome-diff` (`G1`).
- **L0/L1 Pre-LLM Denoising & Context Control (`cli/middleware/text_utils.py`, `cli/middleware/formatting.py`, `inspect`, `ingest-external`)**: channel-aware L0 cleaners, ASCII + CJK bigram tokenization, canonical cross-channel deduplication (`via_channels` / `corroboration_count`), Okapi BM25 + RRF + MMR diversity reranking, `--format compact` single-line index view, full-excerpt `inspect`, and sanitized `ingest-external` batch merge for `verify`.
- **Lazy-Loaded Extended Recipe Layer (`skills/wish-scout/references/channel-recipes.md`) & Sub-Agent Delegation Contract (`SKILL.md`)**: covers categories 0–8 (built-in baseline, notes MCP, paid searchers/readers, container/OS package registries, `/llms.txt`, DeepWiki/Grep.app MCP, aggregators/radars, forums, benchmarks, and official standards) on demand, plus host-agnostic sub-agent isolation and tiered model guidance.

### Changed & Fixed
- Moved `lobsters` to `G2` with query filtering; moved `context7` evidence into a dedicated `docs` bucket; moved preprint tier for `arxiv` / `hf-papers` to `community_report` (`peer_reviewed: false`); added multi-package `--packages`, `--eol-products`, `--topics`, `--crates-sort`, `--hn-sort`, `--pitfall-state`, `--pitfall-targets`, `--include-history`, and multi-dir `SCOUT_PRIVATE_KB_DIRS`.
- Targeted `hn-pitfalls` per shortlisted candidate with automatic pitfall boolean hints and quote stripping; fixed `stop_router` fallback so generic `hn-pitfalls` alone no longer suppresses `DIG_DEEPER` for GitHub repos.
- Fixed unauthenticated remote `typesafe` status reporting `configured: true`, prevented external-injection regexes from dropping trusted `local_repo` / `private_kb` snippets, added random suffixes to `run_id` and namespace deduplication in cross-batch merge, validated `draft.json` `verdict` enum and `hard_constraint_matrix` references in `verify`, fixed relative paths in `references/sidecar-protocol.md`, fixed `examples/decision-card.example.md` references, and synced `references/channel-routing.yaml` with automated drift checking.

## [1.0.0] - 2026-12-10

### Added
- **Lean Pre-Coding Multi-Channel Reconnaissance (`skills/wish-scout/SKILL.md`)**: concise pre-coding discovery workflow upstream of planning/spec tools (`grill-me`, `superpowers`, `gstack`, `/to-spec`), producing a 5-way decision card (`ADOPT` / `COMPOSE` / `ADAPT` / `BUILD` / `PIVOT-KILL`) with a strict Stop Boundary before implementation.
- **Zero-Dependency Concurrent Python 3.9+ CLI (`skills/wish-scout/cli/scout.py`)**: standard-library-only concurrent collectors across `G0–G5` channel groups (`local_repo`, opt-in `private_kb`, GitHub `evergreen`/`nextgen`/`topics`/`awesome-list`/`4D inspect`/`pitfalls`, `npm`, `crates`, `ecosystems`, `deps.dev v3 + ecosyste.ms + OSV.dev`, `OpenSSF Scorecard`, `endoflife.date v1`, `selfh.st`, `HN`, opt-in `lobsters`, `Official MCP Registry`, `Hugging Face`, `ModelScope OpenAPI v1`, `arXiv`, `Context7 v2`) and `D1/D2/D3` research depths, with strict 6-state honesty (`found` / `confirmed-zero` / `none-found` / `unavailable` / `disabled` / `unauthorized`) and temp/XDG storage isolation.
- **Pluggable Multi-Protocol Sidecar Decision Model (`cli/config.py`, `cli/middleware/decision_client.py`)**: native TypeSafe AI Jev (`typesafe`, `/v1/systemone` with `noul`/`choice` primitives, 5-item chunking, `TYPESAFE_API_KEY`, HTTPS/loopback & cross-origin redirect safety) plus `openai`, `anthropic`, and `custom` protocols; includes `sidecar-status`, `sidecar-configure` (`0600` permissions, `--api-key-stdin`, `--api-key-file`, `--test`), and `sidecar-ping` with automatic heuristic fallback when skipped or unreachable.
- **Installer, Validation & Evals**: cross-platform `install.sh`, offline `unittest` suite (`tests/`), `tests/validate.sh`, GitHub Actions CI, and multi-turn eval scenarios (`evals/evals.json`).
