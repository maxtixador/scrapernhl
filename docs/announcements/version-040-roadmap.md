# Version 0.4.x Roadmap

This roadmap tracks the structural work that turns ScraperNHL from a scraper-first package into a dataset and modeling platform.

## Phase 1: Modular NHL internals

- Keep `scrapernhl.nhl.scraper_legacy` as the compatibility import path.
- Move implementation into dedicated internal modules.
- Separate bundle-stage orchestration, replay helpers, and legacy matrix/combo/xG analytics.
- Extract shift-event shaping, on-ice projection helpers, and compatibility wrappers into dedicated modules so the old `scrapernhl.nhl.legacy_engine` path can remain only as an alias.

## Phase 2: Stable data contracts

- Formalize table schemas with explicit versions.
- Normalize bundle tables to deterministic dtypes and column order.
- Attach manifest metadata to bundle and training-dataset artifacts.
- Back the schema layer with frozen NHL, replay, and HockeyTech fixtures so refactors are pinned to stable contracts.

## Phase 3: Historical datasets and ML workflows

- Version feature-set and target registries.
- Build reproducible training datasets from `GameBundle` collections.
- Persist schema versions, game IDs, and feature/target versions alongside parquet outputs.
- Expand beyond baseline event features with score-state and replay-context feature sets plus reusable target registries.

## Phase 4: Batch and warehouse workflows

- Expand optional Polars-backed dataset and feature pipelines.
- Improve historical concatenation and batch transform ergonomics.
- Strengthen warehouse-friendly conventions like schema-stable outputs and manifest-first exports.
- Prefer measured adoption: benchmark `pandas`, `polars`, and `polars_lazy` on the public dataset/feature build paths before changing default engines.

## Phase 5: Canonical contract testing

- Add frozen bundle fixtures for NHL and HockeyTech families.
- Assert schema versions, column invariants, manifests, and feature compatibility across refactors.

## Recommended ML Workflow

1. Build `GameBundle` artifacts with `scrape_game_bundle()` or `scrape_game_bundles()`.
2. Call `bundle.validate_tables(strict=True)` when you need core data-quality checks before export or training.
3. Inspect `list_feature_sets()` and `list_targets()` to choose reproducible feature/target combinations.
4. Use `build_training_dataset()` or `HockeyScraper.scrape_training_dataset()` to generate manifest-backed training artifacts.
5. Persist the resulting `TrainingDataset` with `to_parquet()` so notebooks, marimo apps, and batch jobs share the same manifest-backed artifact.
6. Run `benchmark_historical_engines()` or `benchmark_feature_engines()` before shifting notebook or batch jobs to a different execution engine.

Recommended sequence-style starter targets:
- `next_event_is_goal`
- `is_rush_attempt`
- `score_state_change`
