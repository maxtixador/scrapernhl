# Architecture

This page is the package-structure audit for `0.4.x`. It explains which modules own which behavior, how the main workflows interact, and where the dataframe contracts live.

## Design Goals

- keep one public surface for ordinary users: `HockeyScraper` and `scrape()`
- keep one canonical implementation path per concern
- keep dataframe contracts explicit and versioned
- keep legacy compatibility imports working without letting them remain the true implementation home

## Package Map

```mermaid
flowchart LR
    A["HockeyScraper / scrape()"] --> B["client.py"]
    B --> C["client_dataset.py"]
    B --> D["client_replay.py"]
    B --> E["parsers.py"]
    B --> F["transform.py"]
    B --> G["enrichment.py"]
    B --> H["urls.py"]

    C --> I["dataset.py"]
    C --> J["features.py"]
    C --> K["nhl/stages.py"]

    D --> L["nhl/replay.py"]

    K --> M["nhl/game_pipeline.py"]
    M --> N["nhl/html_pbp.py"]
    M --> O["nhl/html_shifts.py"]
    M --> P["nhl/shift_events.py"]
    M --> Q["nhl/on_ice.py"]
    M --> T["nhl/legacy_metrics.py"]
    M --> W["nhl/utils.py"]

    U["nhl/scrapers/*"] --> B
    R["nhl/scraper_legacy.py"] --> S["nhl/compat.py"]
    R --> N
    R --> O
    R --> V["nhl/html_rosters.py"]
    R --> W
    X["nhl.legacy_engine alias"] --> S
    S --> U

    click B "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/client.py" "_blank"
    click C "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/client_dataset.py" "_blank"
    click D "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/client_replay.py" "_blank"
    click E "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/parsers.py" "_blank"
    click F "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/transform.py" "_blank"
    click G "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/enrichment.py" "_blank"
    click H "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/urls.py" "_blank"
    click I "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/dataset.py" "_blank"
    click J "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/features.py" "_blank"
    click K "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/stages.py" "_blank"
    click L "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/replay.py" "_blank"
    click M "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/game_pipeline.py" "_blank"
    click N "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/html_pbp.py" "_blank"
    click O "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/html_shifts.py" "_blank"
    click P "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/shift_events.py" "_blank"
    click Q "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/on_ice.py" "_blank"
    click T "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/legacy_metrics.py" "_blank"
    click W "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/utils.py" "_blank"
    click U "https://github.com/maxtixador/scrapernhl/tree/master/scrapernhl/nhl/scrapers" "_blank"
    click R "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/scraper_legacy.py" "_blank"
    click S "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/compat.py" "_blank"
    click V "https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/nhl/html_rosters.py" "_blank"

    style A fill:#1e3a5f,stroke:#4a9eff,color:#e8f4ff
    style X fill:#3a2a1e,stroke:#ff9944,color:#ffe8cc
```

## What Each Layer Owns

| Layer | Files | Responsibility |
| --- | --- | --- |
| Public API | `client.py`, `__init__.py`, `cli.py` | User-facing methods, convenience wrappers, CLI surface |
| Unified multi-league ingestion | `urls.py`, `parsers.py`, `transform.py`, `enrichment.py` | HockeyTech and NHL JSON fetch/parse/normalize/enrich path |
| Dataset and ML artifacts | `dataset.py`, `schema.py`, `features.py`, `client_dataset.py` | `GameBundle`, manifests, feature sets, targets, persisted training artifacts |
| Replay workflow | `client_replay.py`, `nhl/replay.py` | Goal replay fetch/match/enrich/join/summary/features |
| NHL convenience scrapers | `nhl/scrapers/*` | Canonical NHL endpoint-specific fetchers for teams, schedule, standings, roster, stats, game, draft, and Central Scouting article resources |
| NHL utilities | `nhl/utils.py` | Event mappings, merge-index/dedup helpers, coordinate normalization, and compatibility utility re-exports |
| NHL game pipeline | `nhl/game_pipeline.py`, `nhl/html_pbp.py`, `nhl/html_shifts.py`, `nhl/stages.py`, `nhl/shift_events.py`, `nhl/on_ice.py` | HTML/API merge, HTML report parsing, shifts, on-ice mapping, strength-state assembly, bundle tables |
| Roster HTML parsing | `nhl/html_rosters.py` | Roster report parsing, officials, scratches, and game-info extraction |
| Legacy compatibility | `nhl/scraper_legacy.py`, `nhl/compat.py`, `nhl/legacy_metrics.py` | Backward-compatible imports, wrapper functions, and older analytics helpers |
| Core infrastructure | `core/http.py`, `core/cache.py`, `core/progress.py`, `core/schema.py`, `core/utils.py` | sessions, retries, cache, Rich control, schema standardization, shared helpers |

## Current Audit Findings

### Stable canonical paths

- NHL convenience scrapers should come from `nhl/scrapers/*`, not from the compatibility wrapper layer.
- Replay should come from `nhl/replay.py`.
- Dataset and ML artifacts should come from `dataset.py` and `features.py`.
- NHL helper constants and utility functions should come from `nhl/utils.py`.
- Bundle assembly should route through `nhl/stages.py` and `nhl/game_pipeline.py`.

### Remaining legacy concentration

`nhl/compat.py` is now the compatibility glue layer. It is not in the NHL game-pipeline execution path and does not own HTML report parsers or generic NHL utility helpers. The old `scrapernhl.nhl.legacy_engine` import path is preserved as an alias in `nhl.__init__` for backward compatibility.

The long-term target is:

```mermaid
flowchart LR
    A[scraper_legacy.py] --> B[compat re-exports only]
    B --> C[game_pipeline.py]
    B --> D[html_pbp.py / html_shifts.py / html_rosters.py]
    B --> E[nhl/utils.py]
    B --> F[legacy_metrics.py]
    B --> G[nhl/scrapers/*]
```

## Workflow Map

### Unified multi-league play-by-play

```mermaid
flowchart LR
    A[url build] --> B[fetch]
    B --> C[parse_pbp]
    C --> D[transform_pbp]
    D --> E[enrichment]
    E --> F[pandas dataframe]
```

### NHL full game pipeline

```mermaid
flowchart LR
    A[JSON PBP API] --> D[game_pipeline]
    B[HTML PBP report] --> D
    C[HTML shifts report] --> D
    D --> E[stages.py]
    E --> F[pbp dataframe]
    E --> G[shifts dataframe]
    E --> H[rosters dataframe]
    E --> I[strengths / matrix]
    F --> J[GameBundle]
    G --> J
    H --> J
    I --> J
```

### Dataset / ML workflow

```mermaid
flowchart LR
    A[Game IDs] --> B[scrape_game_bundle(s)]
    B --> C[GameBundle.validate_tables()]
    C --> D[build_training_dataset / scrape_training_dataset]
    D --> E[TrainingDataset]
    E --> F[to_parquet]
    F --> G[features.parquet + target.parquet + manifest.json]
```

## DataFrame Contracts

The canonical dataframe contracts live in [`scrapernhl/schema.py`](https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/schema.py) and are enforced at the dataset layer.

There are now two deliberate contract layers:

- Public client DataFrames from `HockeyScraper` use `snake_case` column names and validate against `PUBLIC_TABLE_SCHEMAS`.
- Internal dataset/bundle tables keep their own registered `TABLE_SCHEMAS` contracts. They are not silently rewritten to the public client surface.

### Primary named tables

| Table | Schema key | Notes |
| --- | --- | --- |
| Play-by-play | `pbp` | Canonical NHL bundle table; major event identity, score, teams, coordinates, and on-ice columns |
| Shifts | `shifts` | Player shift rows with game/team identity |
| Rosters | `rosters` | Player identity, position, sweater number, team |
| Strengths | `strengths` | Per-second strength-state lookup |
| Replay tracking | `replay_tracking` | Frame-level goal replay rows |
| Replay features | `replay_features` | Modeling features derived from replay tracking |
| Event features | `event_features` | Event-level modeling features from play-by-play |
| Score-state features | `score_state_features` | Score/clock context for event rows |
| Training features | `training_features` | Normalized merged feature output before target building |

### Standardization rules

- Bundle tables normalize dtypes and column order on construction.
- Schema validation is explicit via `bundle.validate_tables()`.
- Training artifacts persist `manifest.json` plus parquet features/targets.
- Top-level `transform_pbp()` remains the canonical place to standardize non-NHL event columns.

## Which Function To Use

| Need | Function |
| --- | --- |
| Quick one-off multi-league dataframe | `HockeyScraper.play_by_play()` or `scrape()` |
| NHL JSON-only play-by-play | `HockeyScraper.scrape_plays()` |
| NHL merged HTML + JSON game dataframe | `HockeyScraper.scrape_game()` |
| Stable multi-table game artifact | `HockeyScraper.scrape_game_bundle()` |
| Historical single-table dataset | `HockeyScraper.scrape_historical_dataset()` |
| Reproducible training artifact | `HockeyScraper.scrape_training_dataset()` |
| Replay rows with context | `HockeyScraper.goal_replay_df()` |
| Replay rows joined back to PBP | `HockeyScraper.goal_replay_with_pbp()` |
| Persisted training artifact round-trip | `TrainingDataset.to_parquet()` / `TrainingDataset.from_parquet()` |

### Public surface rule

If you are calling a public `HockeyScraper` method that returns a `DataFrame`, assume:

- columns are `snake_case`
- the output should validate against a named public schema
- docs/examples should refer to the public names, not internal bundle names

Examples:

- `play_by_play()` -> `game_id`, `event`, `period`, `time_seconds`
- `game_pbp()` -> `game_id`, `event_type`, `time_in_period`, `home_score`, `away_score`
- `goal_replay_df()` -> `x`, `y`, `raw_x`, `raw_y`, `event_id`, `full_name`

## What Still Needs Auditing

- decide whether `compat.py` should remain as a dedicated shim or whether its wrappers should collapse further into `scraper_legacy.py`
- tighten schema coverage for every internal intermediate frame, not just exported artifacts
- continue auditing NHL analytics outputs in `legacy_metrics.py` against the modern schema layer
- expand fixture-backed contract tests for more historical multi-bundle outputs
