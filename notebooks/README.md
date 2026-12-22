# ScraperNHL Tutorial Notebooks

This directory contains interactive Jupyter notebooks to help you learn how to use ScraperNHL.

## New Structure Tutorials (v3.0+)

These notebooks demonstrate the new unified API structure:

1. **01_getting_started.ipynb** - Basic usage and core concepts
2. **02_nhl_data.ipynb** - Working with NHL data
3. **03_other_leagues.ipynb** - QMJHL, OHL, WHL, AHL, and PWHL scrapers
4. **04_advanced_features.ipynb** - Caching, rate limiting, transformations, and replay analysis helpers
5. **05_canonical_workflows.ipynb** - Recommended notebook paths for public DataFrames, replay, bundles, and training datasets

## Archive

The `archive/` folder contains notebooks from previous versions for reference:
- Old multi-league examples (v0.1.5)
- Legacy API demonstrations
- Historical testing notebooks

## Running the Notebooks

```bash
# From the repository root, install the package and notebook dependencies.
pip install -e ".[notebooks,analytics,parquet]"

# Start Jupyter
jupyter notebook

# Or use JupyterLab
jupyter lab
```

The examples fetch live data and may take several minutes; historical season and
game IDs are examples, not current-season defaults. Run notebooks from a
scratch directory if you do not want their export examples to create files in
your working directory. Saved outputs and execution counts are cleared in the
five tutorials listed above and `docs/api_notebook.ipynb`; rerun them to see
fresh results.

## Quick Start

Open `01_getting_started.ipynb` to begin learning ScraperNHL!

If you want the NHL replay workflow specifically, start with:
- `02_nhl_data.ipynb` for `goal_replay_df()`, `goal_replay_with_pbp()`, and `goal_replay_summary()`
- `04_advanced_features.ipynb` for lower-level `tracking_dict_to_df()`, `join_tracking_with_pbp()`, `summarize_tracking_df()`, and dataset engine benchmarks

For the modeling workflow, the notebooks now also demonstrate:
- `bundle.validate_tables(strict=True)` for strict schema checks
- `list_feature_sets()` / `list_targets()` for runtime registry discovery
- `build_training_dataset()` and `scrape_training_dataset()` for manifest-backed training artifacts
- `TrainingDataset.to_parquet()` / `TrainingDataset.from_parquet()` for notebook and marimo round-trips
- `benchmark_historical_engines()` / `benchmark_feature_engines()` before choosing a batch backend

For a shorter “what should I call first?” walkthrough, use `05_canonical_workflows.ipynb`. It is designed as the canonical bridge between the API docs and real notebook work.

## DataFrame contract note

All public `HockeyScraper` DataFrame-returning methods now use `snake_case` columns.

That means notebook code should prefer names like:
- `game_id`
- `event_type`
- `time_in_period`
- `full_name`
- `ppt_replay_url`
- replay coordinates `x`, `y`, `raw_x`, `raw_y`

Internal `GameBundle` tables still keep their own registered dataset schemas, so notebook code should not assume that bundle internals and public client outputs use identical column names.
