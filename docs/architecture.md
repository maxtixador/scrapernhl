# Architecture

This page is the package-structure audit for `0.4.x`. It explains which modules own which behavior, how the main workflows interact, and where the dataframe contracts live.

> **Audit status:** This document records the remaining legacy dependencies. The NHL game, HTML play-by-play, shift, replay, and bundle paths now call their canonical modules directly; other NHL client methods still use legacy wrappers.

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

    B -->|lazy inline imports| R["nhl/scraper_legacy.py"]
    R -->|from .compat import star| S["nhl/compat.py"]
    R --> N
    R --> O
    R --> V["nhl/html_rosters.py"]
    R --> W
    S --> U["nhl/scrapers/*"]
    S --> N
    S --> O
    S --> Q
    T -->|runtime import line 1322| S

    ZZ["nhl/scraper.py"] -->|re-exports| U
    ZZ2["nhl/__init__.py"] -->|from .scraper import star| ZZ
    ZZ2 -->|import compat as legacy_engine| S

    X["nhl.legacy_engine alias (sys.modules shim)"] --> S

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
    style S fill:#5a2a2a,stroke:#ff6666,color:#ffe0e0
    style R fill:#5a2a2a,stroke:#ff6666,color:#ffe0e0
```

## What Each Layer Owns

| Layer | Files | Responsibility |
| --- | --- | --- |
| Public API | `client.py`, `__init__.py`, `cli.py` | User-facing methods, convenience wrappers, CLI surface |
| Unified multi-league ingestion | `urls.py`, `parsers.py`, `transform.py`, `enrichment.py` | HockeyTech and NHL JSON URL construction, fetch/parse/normalize/enrich path |
| Dataset and ML artifacts | `dataset.py`, `schema.py`, `features.py`, `client_dataset.py` | `GameBundle`, manifests, feature sets, targets, persisted training artifacts |
| Replay workflow | `client_replay.py`, `nhl/replay.py` | Goal replay fetch/match/enrich/join/summary/features |
| NHL convenience scrapers | `nhl/scrapers/*` | Canonical NHL endpoint-specific fetchers for teams, schedule, standings, roster, stats, game, draft, and Central Scouting article resources |
| NHL scraper bridge | `nhl/scraper.py` | Re-exports `scrapers/*` symbols into `nhl/__init__`; not a canonical module — exists only to satisfy `from .scraper import *` in `nhl/__init__.py` |
| NHL utilities | `nhl/utils.py` | Event mappings, merge-index/dedup helpers, coordinate normalization, and compatibility utility re-exports |
| NHL game pipeline | `nhl/game_pipeline.py`, `nhl/html_pbp.py`, `nhl/html_shifts.py`, `nhl/stages.py`, `nhl/shift_events.py`, `nhl/on_ice.py` | HTML/API merge, HTML report parsing, shifts, on-ice mapping, strength-state assembly, bundle tables |
| Roster HTML parsing | `nhl/html_rosters.py` | Roster report parsing, officials, scratches, and game-info extraction |
| Legacy compatibility | `nhl/scraper_legacy.py`, `nhl/compat.py`, `nhl/legacy_metrics.py` | Backward-compatible imports, wrapper functions, and older analytics helpers |
| Core infrastructure | `core/http.py`, `core/cache.py`, `core/progress.py`, `core/schema.py`, `core/utils.py` | sessions, retries, cache, Rich control, schema standardization, shared helpers |

## Current Audit Findings

### Stable canonical paths

- NHL convenience scrapers should come from `nhl/scrapers/*`, not from the compatibility wrapper layer.
- HockeyTech play-by-play should route through `config.LEAGUES`, `urls.build_pbp_url()`, `parsers.parse_pbp()`, and `transform.transform_pbp()`. `core/hockeytech.py` is a backward-compatible helper and should not own duplicate league IDs, API keys, or URL maps.
- URL builders own endpoint query serialization. Use the helpers in `urls.py`, which encode query parameters with `urllib.parse.urlencode`, instead of assembling query strings at call sites.
- Replay should come from `nhl/replay.py`.
- Dataset and ML artifacts should come from `dataset.py` and `features.py`.
- NHL helper constants and utility functions should come from `nhl/utils.py`.
- Bundle assembly should route through `nhl/stages.py` and `nhl/game_pipeline.py`.

### Verified import traces

The following traces were verified by reading actual source imports, not by assumption.

#### NHL function call path through `client.py`

```
HockeyScraper.scrape_plays() / other NHL methods
  → client.py (lazy inline imports)
    → nhl/scrapers/*, nhl/shift_events.py, nhl/on_ice.py
    → nhl/game_pipeline.py and nhl/legacy_metrics.py
```

Client methods no longer import through `nhl/scraper_legacy` or `nhl/compat`.
The NHL package initializer and other compatibility paths still load those
modules, so their removal requires further migration and a release-cycle review.

Bundle assembly reuses the game pipeline's PBP, shifts, and API response from one collection instead of fetching them again for each table.

#### `nhl/game_pipeline.py` reverse dependency on `legacy_metrics`

```
nhl/game_pipeline.py
  → nhl/legacy_metrics.seconds_matrix  (top-level import, line 24)
```

**[FINDING]** `game_pipeline.py` imports `seconds_matrix` from `legacy_metrics`. This means the canonical game pipeline directly depends on a legacy analytics module. This is not shown in any prior diagram.

#### `nhl/legacy_metrics.py` runtime import of `compat`

```
nhl/legacy_metrics.py  (line 1322, inside a function body)
  → nhl/compat.build_on_ice_wide
  → nhl/compat.scrape_game
  → nhl/compat.scrape_shifts
```

**[FINDING]** `legacy_metrics` has a runtime (lazy) import from `compat`. This means the canonical pipeline path — `game_pipeline` → `legacy_metrics` → `compat` — creates a hidden dependency on the compatibility layer at runtime. `compat` is in the execution path.

#### `nhl/scraper.py` undocumented bridge module

`nhl/__init__.py` does `from .scraper import *`. `nhl/scraper.py` is a re-export module that forwards symbols from `scrapers/*` into the package namespace. It also has a `__getattr__` lazy-load fallback. This module was absent from previous architecture diagrams.

#### `nhl/scrapers/*` arrow direction was wrong

The previous diagram showed `nhl/scrapers/*` → `client.py`. This is backwards. `scrapers/*` modules import only from `core/` (http, cache, progress, utils). They do not import from `client.py`.

### Remaining legacy concentration

**[FINDING]** The previous claim that "`nhl/compat.py` is not in the NHL game-pipeline execution path" is incorrect. Three separate chains reach `compat` at runtime:

1. `client.py` → `scraper_legacy` → `compat` (remaining legacy-backed client methods)
2. `game_pipeline` → `legacy_metrics` → `compat` (runtime import inside function)
3. `nhl/__init__` imports `compat` directly as `legacy_engine` and registers it in `sys.modules`

`compat` is not compatibility glue — it is an active execution dependency.

The long-term target remains:

```mermaid
flowchart LR
    A[scraper_legacy.py] --> B[compat re-exports only]
    B --> C[game_pipeline.py]
    B --> D[html_pbp.py / html_shifts.py / html_rosters.py]
    B --> E[nhl/utils.py]
    B --> F[legacy_metrics.py]
    B --> G[nhl/scrapers/*]
```

But this is not the current state. The migration is incomplete.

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
    A[Game IDs] --> B["scrape_game_bundle(s)"]
    B --> C["GameBundle.validate_tables()"]
    C --> D["scrape_historical_dataset / scrape_training_dataset"]
    D --> E[TrainingDataset]
    E --> F["to_parquet()"]
    F --> G["features.parquet + target.parquet + manifest.json"]
```

`scrape_historical_dataset` lives in `client_dataset.py` and is exposed via `HockeyScraper.scrape_historical_dataset()`. It is distinct from `scrape_training_dataset` — it returns a single flat table rather than a `TrainingDataset` artifact.

### Replay workflow

```mermaid
flowchart LR
    A[game_id + event_id] --> B[nhl/replay.py]
    B --> C[goal_replay_tracking table]
    B --> D[goal_replay_features table]
    C --> E[goal_replay_df]
    D --> F[goal_replay_features_df]
    E --> G["goal_replay_with_pbp (joined to PBP)"]
    F --> G
```

`replay_tracking` and `replay_features` tables are registered in both `TABLE_SCHEMAS` (internal bundle keys) and `PUBLIC_TABLE_SCHEMAS` (as `goal_replay_tracking` and `goal_replay_features`). They were previously orphaned from all workflow diagrams.

## DataFrame Contracts

The canonical dataframe contracts live in [`scrapernhl/schema.py`](https://github.com/maxtixador/scrapernhl/blob/master/scrapernhl/schema.py) and are enforced at the dataset layer.

There are now two deliberate contract layers:

- Public client DataFrames from `HockeyScraper` use `snake_case` column names and validate against `PUBLIC_TABLE_SCHEMAS`.
- Internal dataset/bundle tables keep their own registered `TABLE_SCHEMAS` contracts. They are not silently rewritten to the public client surface.

### Error boundary behavior

**[VERIFIED]** The following behavior is explicitly implemented in `schema.py`:

| Operation | Behavior |
| --- | --- |
| `TableSchema.validate(df)` | Raises `ValueError` if any required columns are absent; `strict=True` also checks core data quality |
| `TableSchema.normalize(df)` | Converts valid numeric columns; logs and preserves columns containing malformed values |
| `validate_public_table(df, name)` | Calls `schema.validate(df)` without normalizing; accepts `strict=True` |
| `normalize_public_table(df, name)` | Normalizes and adds missing required columns as `pd.NA`, without validating values |
| Unknown `table_name` in `validate_public_table` | Returns the input unchanged, or raises `ValueError` in strict mode |
| Unknown `table_name` in `normalize_public_table` | Returns `df.copy()` unchanged |

Missing required columns are an error when validation is called; normalization
can add them as null columns. Strict validation checks core values, including
malformed numeric values retained by schema normalization. It cannot recover
values discarded earlier by an upstream parser or transformation.

### Which layer validates against which schema

| Caller | Schema registry | When |
| --- | --- | --- |
| `HockeyScraper` public methods | `PUBLIC_TABLE_SCHEMAS` | After `normalize_public_table()` at the client boundary |
| `GameBundle.validate_tables()` | `TABLE_SCHEMAS` | On demand; not called automatically on construction |
| `TrainingDataset` | `TABLE_SCHEMAS` | On `build_training_dataset()` call |
| Internal pipeline functions | None | No intermediate validation is enforced |

**[FINDING]** There is no enforcement mechanism preventing internal pipeline functions from producing frames that bypass schema validation entirely. `validate_tables()` must be called explicitly.

### Primary named tables

| Table | Schema key | Schema registry | Notes |
| --- | --- | --- | --- |
| Play-by-play | `pbp` | `TABLE_SCHEMAS` | Canonical NHL bundle table; major event identity, score, teams, coordinates, and on-ice columns |
| Shifts | `shifts` | `TABLE_SCHEMAS` | Player shift rows with game/team identity |
| Rosters | `rosters` | `TABLE_SCHEMAS` | Player identity, position, sweater number, team |
| Strengths | `strengths` | `TABLE_SCHEMAS` | Per-second strength-state lookup |
| Replay tracking | `replay_tracking` | `TABLE_SCHEMAS` | Frame-level goal replay rows |
| Replay features | `replay_features` | `TABLE_SCHEMAS` | Modeling features derived from replay tracking |
| Event features | `event_features` | `TABLE_SCHEMAS` | Event-level modeling features from play-by-play |
| Score-state features | `score_state_features` | `TABLE_SCHEMAS` | Score/clock context for event rows |
| Training features | `training_features` | `TABLE_SCHEMAS` | Normalized merged feature output before target building |
| Public goal replay tracking | `goal_replay_tracking` | `PUBLIC_TABLE_SCHEMAS` | Public snake_case version of `replay_tracking` |
| Public goal replay features | `goal_replay_features` | `PUBLIC_TABLE_SCHEMAS` | Public snake_case version of `replay_features` |
| Public PBP | `play_by_play` | `PUBLIC_TABLE_SCHEMAS` | Multi-league normalized PBP |
| Public game PBP | `game_pbp` | `PUBLIC_TABLE_SCHEMAS` | NHL-specific merged HTML+JSON PBP |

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

Items are grouped by release scope. **0.4.0** items should be resolved before tagging the release. **Deferred** items are accepted known debt, targeted at 0.5.x.

### Before 0.4.0

#### 1. Add deprecation markers to `compat` and `scraper_legacy` exports

**Done.** Every wrapper function in `nhl/compat.py` now calls `warnings.warn(..., DeprecationWarning, stacklevel=2)` naming the canonical replacement. `nhl/scraper_legacy.py` emits a module-level `DeprecationWarning` on import.

#### 2. Resolve `nhl/scraper.py` bridge module

**Done.** `nhl/scraper.py` now has a module-level docstring that explains its purpose (re-export bridge, not a canonical implementation home), its role in the layer table, and guidance for new callers. It is documented rather than removed.

#### 3. Lock down `nhl/__init__.py` `__all__`

**Done.** `nhl/__init__.py` no longer does `from .scraper import *`. It now has an explicit named import list (gated by `nhl/scraper.py`'s `__all__`) and a fully enumerated `__all__` covering all public symbols. Internal helpers (underscore-prefixed names) and lazy-loaded legacy names are excluded from the package namespace.

### Deferred to 0.5.x

#### 4. Cut `client.py`'s direct dependency on `scraper_legacy`

**Done for 0.5.0.** NHL client methods now import their implementations
directly from the scraper, pipeline, shift, on-ice, and analytics modules.
Compatibility modules remain available, and package-level and other internal
dependencies still need to be migrated before removal.

#### 5. Remove the `game_pipeline` → `legacy_metrics` top-level import

`game_pipeline.py` imports `seconds_matrix` from `legacy_metrics` at module load time (line 24). `legacy_metrics` then lazily imports from `compat`. Moving `seconds_matrix` to `nhl/utils.py` or `nhl/shift_events.py` would break this chain without requiring a full pipeline rewrite.

#### 6. Intermediate frame schema coverage

Internal pipeline functions in `game_pipeline.py`, `stages.py`, and `on_ice.py` produce intermediate DataFrames with no schema validation. Coverage ends at the `GameBundle` boundary. Adding `TableSchema` spot-checks at the most error-prone merge points is a quality-of-life improvement, not a blocker.

#### 7. Expand fixture-backed contract tests

Contract tests should fail if any public `HockeyScraper` method returns a DataFrame missing a required column from its `PUBLIC_TABLE_SCHEMAS` entry. Currently only some exported artifacts have coverage. Expanding this requires completed work on items 1–3 first.

## Enforcement Plan

Three of the four mechanisms are targeted at 0.4.0. The fourth is a 0.5.x follow-on once the deprecation period has run.

| Mechanism | Target | Status | What it enforces |
| --- | --- | --- | --- |
| `__all__` in `nhl/__init__.py` | 0.4.0 | **Done** | Prevents internal symbols leaking from `scrapernhl.nhl` |
| `DeprecationWarning` in each `compat` export | 0.4.0 | **Done** | Gives users one release cycle warning before removal |
| CI import-guard (`deprecated_paths.txt` + `tools/check_deprecated_imports.py`) | 0.4.0 | **Done** | Fails CI if any non-allowlisted file imports from `scraper_legacy` or `compat` |
| Remove `scraper_legacy` / `compat` entirely | Future release | Deferred | Completes the migration after the compatibility period |
