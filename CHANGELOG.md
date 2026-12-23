# Changelog

All notable changes to ScraperNHL will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Python 3.14 and 3.15 support, with both versions included in the CI matrix.

### Fixed
- Prevented an NHL roster parser crash with older selectolax versions and corrected CI interpreter selection and platform-dependent tests.
- HockeyTech period normalization handles pandas' nullable string dtype without conversion errors or pandas deprecation warnings.
- NHL game scraping handles nullable shot coordinates without a NumPy condition error; shot danger is left missing when the available coordinates cannot determine it.
- NHL overtime shifts and play-by-play events now use the parsed numeric period instead of the HTML `OT` label, preventing invalid-period warnings.
- Legacy JSON cache entries migrate on access without spurious warnings or a TTL reset; the shared cache directory no longer has its JSON files deleted during initialization.
- Empty cached API responses no longer trigger unnecessary repeat requests.
- NHL league-wide schedules now combine and deduplicate weekly schedules for the requested season, including preseason and playoffs.
- NHL league-wide skater and goalie stats now collect team-specific results instead of requesting the unsupported `all` club. Players traded between teams have one row per team.
- NHL team discovery now maps available names and abbreviations and distinguishes franchise IDs from team IDs. The `franchise` source no longer labels a franchise ID as a team ID.
- NHL season team discovery uses the actual season start for delayed seasons rather than querying standings before play began.
- NHL stats apply `limit` to normalized results and reject unsupported filters instead of silently ignoring them. URL helpers now forward supported filters and report when league-wide data requires multiple requests.

## [0.5.0] - Pending release

### Added
- Recorded public-client response fixtures now cover play-by-play, player statistics, schedules, rosters, and standings across all six leagues, HockeyTech player profiles and season/team metadata, plus selected NHL plays, replay, seasons, standings, team stats, and draft responses.
- New user-facing docs pages, `docs/notebook-workflows.md` and `docs/release-checklist.md`, now document the canonical notebook workflow, public DataFrame contract expectations, and the practical release gate used for `0.4.0`.
- New `notebooks/05_canonical_workflows.ipynb` demonstrates the recommended progression from `play_by_play()` / `game_pbp()` to replay helpers, bundles, and training datasets.
- `HockeyScraper.central_scouting_rankings()` and canonical Central Scouting scrapers in `scrapernhl.nhl.scrapers.draft` now use the real NHL draft rankings API (`/v1/draft/rankings/{year}/{category}`) and return one row per ranked prospect.
- `TrainingDataset` now has `to_parquet()` / `from_parquet()` helpers so manifest-backed feature/target artifacts can be saved and reloaded cleanly in notebooks, marimo, and batch workflows.
- `HockeyScraper.scrape_training_dataset()` and `scrape_training_dataset_async()` now build training datasets directly from game IDs through the client facade instead of requiring a manual bundle→feature→target pipeline in user code.
- The target registry now also exposes `next_event_is_goal`, `is_rush_attempt`, and `score_state_change` for richer baseline ML labeling workflows.
- A frozen persisted training-dataset fixture now round-trips through the parquet artifact path in contract tests, so the manifest/export workflow is pinned by regression coverage rather than only unit-level examples.
- New architecture documentation in `docs/architecture.md` now maps the package by responsibility, shows workflow diagrams, and documents the current dataframe-contract layer and legacy-reduction plan.
- New dedicated NHL HTML parser modules, `scrapernhl.nhl.html_pbp` and `scrapernhl.nhl.html_shifts`, now own the HTML report fetch/parse workflow that previously lived inside `legacy_engine.py`.
- New dedicated NHL roster-report parser module, `scrapernhl.nhl.html_rosters`, now owns roster, scratches, officials, and game-info parsing that previously lived inside `legacy_engine.py`.
- New dedicated NHL utility module, `scrapernhl.nhl.utils`, now owns helper constants and compatibility utilities like `EVENT_MAPPING`, coordinate normalization, merge-index helpers, and time/HTTP utility re-exports that previously lived inside `legacy_engine.py`.
- New dedicated NHL compatibility wrapper module, `scrapernhl.nhl.compat`, now owns the remaining endpoint wrapper functions that previously lived in `legacy_engine.py`.
- `HockeyScraper('nhl').game_pbp(game_id)` — new shorthand that returns the play-by-play `DataFrame` directly without unwrapping a `GameBundle`. Equivalent to `scrape_game_bundle(game_id).tables["pbp"]`.
- Play-by-play DataFrames now include per-slot on-ice player columns: `home_id_1`–`home_id_6`, `home_fullName_1`–`home_fullName_6`, `home_position_1`–`home_position_6`, and matching `away_*` columns. Position codes come from the API roster. The `pbp` schema `column_order` surfaces these columns in a logical sequence after strength state and event-player columns.
- `scrape_multiple_games()` now runs requests in parallel via `ThreadPoolExecutor` (new `max_workers` parameter, default 4). Previously sequential; 4 games now complete in ~1× instead of 4× the per-game latency. Failed games are collected and reported together in a single summary warning.
- `tests/conftest.py` — new `scrapernhl_caplog` pytest fixture that captures `scrapernhl` log output correctly despite `propagate=False` on the package logger.
- `HockeyScraper('nhl').goal_replay_df()` now returns goal replay tracking as a DataFrame in one step, and it can automatically load `rosterSpots` from game data to enrich rows with player metadata such as `fullName`, `positionCode`, and `sweaterNumber`.
- `HockeyScraper('nhl').goal_replay_df()` now also enriches replay rows with matched goal-event and game context from `get_game_data()`, including fields like `eventType`, `period`, `timeInPeriod`, `scoringPlayerId`, `gameDate`, `venue`, and home/away team metadata when the replay URL can be matched to a play.
- `HockeyScraper('nhl').goal_replay_df()` now also derives analysis-friendly team context on each replay row, including `entityTeam`, `entityTeamSide`, `eventTeam`, `eventTeamSide`, `isHomeTeam`, and `isEventTeam`, plus extra goal-detail fields like `goalStrength`, `shotType`, `isEmptyNet`, and `isGameWinningGoal` when present in the matched play.
- `HockeyScraper('nhl').goal_replay_with_pbp()` now joins replay tracking rows back to the full play-by-play event table by `eventId`, and `HockeyScraper('nhl').goal_replay_summary()` now returns one row per replay entity with start/end position, distance traveled, speed, and time-to-goal style aggregates.
- `join_tracking_with_pbp()` and `summarize_tracking_df()` are now exported at the top level for notebook workflows alongside `tracking_dict_to_df()`.
- `GameBundle` now provides a stable multi-table artifact for game-level datasets, with Parquet export/import helpers and optional snake_case column output for warehouse-oriented workflows.
- `HockeyScraper.scrape_game_bundle()` / `scrape_game_bundles()` now expose a dataset-oriented NHL workflow that returns structured tables like `pbp`, `shifts`, `rosters`, `matrix`, and `strengths` instead of forcing everything through one merged DataFrame.
- `build_replay_feature_frame()` and `HockeyScraper.goal_replay_features()` now generate ML-friendly frame-level replay features such as `time_to_goal`, `distance_to_event`, and scorer/shooter/assist role flags.
- NHL bundle construction now routes through explicit staged helpers in `scrapernhl.nhl.stages`, separating fetch and derive steps from the client surface instead of embedding the entire assembly flow directly in `client.py`.
- Bundle tables now normalize known schemas to deterministic nullable dtypes on construction, and `GameBundle.to_polars()` / `build_historical_table(..., engine='polars')` provide an optional Polars-backed path for batch-oriented workflows.
- `build_event_feature_frame()`, `build_historical_feature_frame()`, and `HockeyScraper.scrape_historical_dataset()` now add a broader event-level historical feature pipeline beyond replay-only analysis.
- `scrapernhl.nhl.legacy_engine` now contains the extracted historical NHL implementation body, while `scrapernhl.nhl.scraper_legacy` remains as a thin backward-compatible shim.
- Formal schema contracts now live in `scrapernhl.schema`, including versioned `TableSchema`, `FeatureSetSpec`, `TargetSpec`, and `DatasetManifest` objects for bundle and training-dataset workflows.
- `build_training_dataset()` is now exported at the top level and returns manifest metadata that records feature-set versions, target version, schema versions, and game lineage.
- NHL replay helpers now live in `scrapernhl.nhl.replay`, and dataset/replay client workflows now route through dedicated helper modules instead of keeping those implementations directly inside `client.py`.
- The large matrix/combo/xG analytics block has been split out of `scrapernhl.nhl.legacy_engine` into `scrapernhl.nhl.legacy_metrics`.
- NHL shift-event shaping and on-ice projection helpers now live in `scrapernhl.nhl.shift_events` and `scrapernhl.nhl.on_ice`, further reducing `legacy_engine.py` to orchestration and compatibility glue.
- `benchmark_historical_engines()`, `benchmark_feature_engines()`, `list_feature_sets()`, `list_targets()`, and `build_score_state_feature_frame()` are now exported for notebook and ML workflows.
- Frozen contract fixtures now cover canonical NHL bundle, replay-tracking, and HockeyTech event surfaces.
- Explicit `use_rich` toggles are now available across the centralized progress helpers and the older Rich-emitting NHL/batch functions, so notebooks, scripts, and library callers can disable Rich output consistently.
- The NHL facade on `HockeyScraper` now forwards `use_rich` through wrappers like `scrape_plays()`, `standings_by_date()`, `team_stats()`, `draft()`, `draft_records()`, and `team_draft_history()` so callers do not need to drop to module-level functions to control Rich output.
- The Click CLI now supports a top-level `--rich/--no-rich` switch and forwards that setting into the supported NHL scraping commands.
- Batch scraping now exposes explicit retry controls for transient failures: `HockeyScraper.scrape_multiple_games()`, `scrape_multiple_games_async()`, and the older NHL `scrapeMultipleGames()` helper all accept `max_retries` and `retry_delay`, and low-level HTTP fetchers now retry transient HTML/JSON transport errors like prematurely terminated responses.
- `PBPAnalyticsTables`, `build_nhl_pbp_analytics_tables()`, `HockeyScraper.pbp_analytics_tables()`, and `HockeyScraper.game_pbp_analytics()` now turn one NHL `game_pbp()` DataFrame into the legacy strength/on-ice analytics tables directly, including a new `toi_by_player_and_score_state` table with player-perspective `score_diff` and `score_state`.
- `HistoricalPBPAnalyticsTables`, `build_historical_nhl_pbp_analytics_tables()`, and `HockeyScraper.historical_pbp_analytics()` now aggregate those NHL analytics tables across multiple games with `games_played` lineage.
- Explicit schema contracts now cover the NHL analytics tables too, including `toi_by_strength`, `toi_by_player_and_strength`, `toi_by_player_and_score_state`, `on_ice_stats_by_player_strength`, combo tables, and team-strength tables.
- NHL PBP analytics now also expose `team_strength_score_state_aggregates` and `score_adjusted_team_strength_aggregates` so score-state splits and tied-state-style weighted team aggregates are available as explicit tables instead of only as row-level context columns.
- The NHL analytics layer now accepts canonical `game_pbp()` columns directly (`eventType`, `period`, `timeInPeriod`) instead of requiring callers to preserve the older `Event`, `Per`, and `Time` aliases.

### Changed
- **0.5.0 migration:** `HockeyScraper.scrape_plays()` returns snake_case columns (`game_id`, `event_id`, `type_desc_key`) instead of legacy camelCase names. The lower-level `scrapePlays()` output is unchanged.
- HockeyTech play-by-play treats empty first- and second-assist IDs as missing values while preserving and warning about nonempty malformed IDs.
- NHL client methods now route directly to their implementation modules instead of importing through the deprecated `scraper_legacy` shim; compatibility imports remain available.
- Default pytest runs now exclude live integration tests via the `integration` marker. Deterministic local checks run with `pytest -q`; live API coverage is selected explicitly with `pytest -m integration`.
- URL builders now serialize query parameters with `urllib.parse.urlencode` instead of manual string concatenation, reducing escaping drift across HockeyTech, LeagueStat, and NHL Records endpoints.
- `scrapernhl.core.hockeytech` now delegates to the canonical league config, URL builder, parser, and transform pipeline instead of maintaining duplicate HockeyTech configuration and play-by-play URL construction.
- WHL and QMJHL regular-season overtime configuration comments now document the verified 2015-16 3-on-3 format change as a strength-format change only. The OT clock remains 300 seconds for historical game-seconds calculations, so no `ot_period_length_history` override is needed.
- `goal_replay_df()` / `tracking_dict_to_df()` now expose both coordinate systems: original sprite coordinates in `raw_x` / `raw_y`, and public PBP-aligned feet coordinates in `x` / `y` (with `rink_x` / `rink_y` retained as explicit aliases).
- Public `HockeyScraper` DataFrame-returning methods now normalize their output to a snake_case contract consistently, including NHL-specific surfaces like `game_pbp()`, replay helpers, draft/scouting helpers, and legacy analytics wrappers. Internal bundle tables keep their own schema contracts instead of being silently rewritten to the public surface.
- Public client DataFrame surfaces now have explicit schema contracts in `scrapernhl.schema`, and the client normalizer now stamps/validates those contracts without breaking sparse or partially mocked responses.
- The duplicated NHL schedule / standings / team-stats / draft / game convenience implementations at the top of `scrapernhl.nhl.legacy_engine` now delegate to the canonical `scrapernhl.nhl.scrapers.*` modules instead of maintaining parallel fetch/normalize bodies.
- The duplicated legacy replay/team/roster convenience helpers in `scrapernhl.nhl.legacy_engine` now also delegate to canonical `scrapers.*` implementations, further reducing the legacy engine to orchestration and compatibility glue.
- The canonical NHL game pipeline now lives in `scrapernhl.nhl.game_pipeline`; `legacy_engine.py` re-exports it for backward compatibility instead of remaining the implementation home for `scrape_html_pbp()`, `scrape_shifts()`, and `scrape_game()`.
- `scrapernhl.nhl.game_pipeline` no longer routes HTML/report fetches back through `legacy_engine.py`; it now depends directly on the canonical HTML modules and NHL scraper modules, leaving `legacy_engine.py` as a much smaller compatibility facade plus remaining roster HTML parsing helpers.
- `legacy_engine.py` no longer owns roster/officiating HTML parsing either; those helpers now live in `scrapernhl.nhl.html_rosters`, leaving the module as a thin compatibility facade.
- `legacy_engine.py` no longer owns the generic NHL utility helpers either; those now route through `scrapernhl.nhl.utils`, leaving the module closer to a pure legacy wrapper layer.
- `legacy_engine.py` has been removed; its former endpoint wrappers now live in `scrapernhl.nhl.compat`, and the old `scrapernhl.nhl.legacy_engine` import path is preserved as a package-level alias for backward compatibility.
- `build_score_state_feature_frame()` now normalizes to its own registered schema contract, and `build_training_dataset()` now validates target-required columns before building labels.
- `scrape_pbp()` and `scrape_game_pbp()` are now deprecated aliases for `play_by_play()` — they continue to work but emit `DeprecationWarning`. Use `play_by_play()` directly.
- `get_session()` no longer returns a module-level singleton — each `HockeyScraper` instance now owns an independent `requests.Session`. Previously all instances shared one session object, meaning a corrupted connection pool in one scraper affected all others in the same process.
- `scrape_multiple_games()` now preserves backward compatibility by returning a concatenated `DataFrame` by default, but it can also return a structured `ScrapeResult` envelope when `return_errors=True`. `play_by_play_async()` and `scrape_multiple_games_async()` now add async collection paths to the unified client.
- Default season resolution now prefers lazy bootstrap/API discovery when current-season metadata is available, instead of blindly trusting the hardcoded `default_season` values in config.
- Bundle manifests now record the live `TABLE_SCHEMAS` version for each exported table instead of assuming an older fixed schema version in Parquet metadata.
- `GameBundle` now keeps normalization on construction but exposes explicit `validate_tables()` for strict schema enforcement, preserving backward-compatible partial bundle assembly while supporting reproducible contract checks.
- NHL legacy strength processing inside `scrape_game()` / `scrape_game_async()` is now vectorized in `build_strength_segments_from_shifts()` and `strengths_by_second_from_segments()`, removing the heaviest row-by-row DataFrame iteration from the measured hot path.
- NHL legacy `scrape_game()` / `scrape_game_async()` now reuse prebuilt sweater-number lookup maps and boolean roster slicing for on-ice player/name resolution instead of rebuilding pandas query/index maps repeatedly.
- NHL legacy merge-index generation now uses direct grouped `cumcount()` instead of building concatenated string keys, and several derived on-ice count/strength columns are now assigned in a single batch to reduce DataFrame mutation overhead inside `scrape_game()` / `scrape_game_async()`.
- NHL legacy strength-segment aggregation now uses grouped `sum().unstack()` instead of `pivot_table()` when collapsing shift change rows, reducing one of the remaining measured hotspots in `build_strength_segments_from_shifts()`.
- NHL legacy `scrape_game()` / `scrape_game_async()` now fetch HTML play-by-play, game API data, and shift reports in parallel via shared internal orchestration helpers, and the pipeline now reuses the same game API payload when building shifts instead of fetching it twice.
- `tracking_dict_to_df()` can now accept roster data directly and enrich goal replay tracking rows with player metadata when available.
- `tracking_dict_to_df()` can now also stamp constant event/game context columns onto replay rows, making the output closer to an analysis-ready event table instead of just spatial tracking coordinates.
- `tracking_dict_to_df()` now derives replay attacking-direction and zone context when the matched play includes orientation fields like `homeTeamDefendingSide`, including columns such as `eventTeamAttackingSide`, `entityAttackingSide`, `eventTeamZone`, and `entityZone`.
- `game_pbp()` now includes cleaner derived event-context fields for notebook and ML workflows: score-state columns (`score_diff_for`, `score_state`), previous-event timing/movement columns, shot/rebound flags, and simple danger tiers. Temporary assembly-only columns like `teamId_` are now removed after coalescing.
- `game_pbp()` now uses clearer public event columns: `eventType`, `eventDescription`, and `eventNumber`. Ambiguous/internal columns such as `event_api`, `Description`, `#`, `merge_idx`, `timeRemaining_api`, `typeCode_1`, and `teamId_` are no longer part of the public output surface.
- `game_pbp()` now fills canonical `eventType` values for shift-style rows as well, so downstream analytics can target `eventType` consistently even when ON/OFF events are present. The older `Event` / `Per` / `Time` fields remain as compatibility aliases, but they are no longer the primary interface.
- `GameBundle` now exposes a manifest view, writes manifest metadata into `bundle.json`, supports lazy Polars views, and `build_historical_table(..., engine='polars_lazy')` now supports lazy batch dataset workflows.
- `FEATURE_REGISTRY` and `TARGET_BUILDERS` now carry versioned metadata instead of raw functions only, making historical feature builds more reproducible and easier to track across model iterations.

### Fixed
- Schema normalization now logs and preserves columns containing malformed numeric values instead of replacing those values with nulls, allowing strict bundle validation to identify them.
- PBP-derived training and historical features retain one row per PBP record when event IDs are missing or duplicated. Bundle PBP, `game_pbp()`, and event features move shift clock values from `duration` to `shift_duration`, separating them from numeric event durations for Polars and Parquet export.
- Replay tracking normalizes blank puck sweater numbers to nullable integers, allowing replay-enabled bundles to round-trip through Parquet.
- Replay-enabled game bundles accept normalized replay URLs and tracking columns, and compute replay features separately for each clip.
- Updated the five documented tutorials and API notebook for current snake_case columns, explicit historical NHL standings dates, and current client workflows.
- Strict NHL game PBP validation accepts missing periods for pregame and anthem events while still requiring periods for game events.
- `_fetch()` now normalizes request, HTTP status, rate-limit, and JSON/JSONP decode failures into package-level exceptions with league, URL, status, and response context instead of leaking raw `requests` or JSON exceptions.
- Non-NHL `roster()` enrichment now tolerates empty roster payloads and missing `name` columns, returning an empty metadata-stamped DataFrame instead of crashing during name splitting.
- Corrected WHL `league_id` from `7` to `26` in `config.py` and `endpoints.md`; the HockeyTech API returns `26` in all WHL game records regardless of what value is sent, confirming `26` is the canonical league ID.
- `game_pbp()` no longer crashes on live NHL games when score-state derivation encounters pandas nullable boolean masks; score-state assignment now coerces those masks safely before `np.select`.
- `build_stats_url()` now respects the NHL `session` parameter instead of always forcing regular season (`/2`). Playoff and preseason callers can now correctly request `/1` and `/3` endpoints through the unified URL builder and functional API.
- `scrapernhl.core.hockeytech.scrape_game()` no longer imports the removed `scrapernhl.qmjhl` package on its default cleaning path. It now uses the shared `transform_pbp()` pipeline, so the generic HockeyTech wrapper works again for QMJHL/OHL/WHL/AHL/PWHL without a custom `clean_fn`.
- Live non-NHL integration tests now skip cleanly when HockeyTech hosts cannot be resolved from the current environment. Previously restricted/offline environments reported false scraper failures instead of an explicit integration skip.
- NHL `transform_pbp()` now computes cumulative score columns correctly when given home-team context, instead of silently leaving NHL scores at zero.
- HockeyTech/AHL event parsing now normalizes shot/detail fields to snake_case earlier, reducing downstream mixed-schema handling.
- `engineer_xg_features()` now accepts unified event-schema aliases like `shot_distance_ft`, `shot_angle_deg`, `time_seconds`, and `score_home` / `score_away`, and it now stamps a `feature_version` column for reproducibility.
- The binary cache layer now uses `msgpack` instead of JSON payloads, old cache files are cleared on upgrade, and cache reads/writes are materially smaller and faster for large PBP payloads.
- `RateLimiter.wait()` no longer holds its lock while sleeping, so concurrent threads are rate-limited without being unnecessarily serialized.
- `enrich_stats()` now tolerates minimal bootstrap team payloads that do not include `team_code`, falling back safely when only `id` is available.
- Typing/runtime hardening landed across `core/`, parser, enrichment, URL, and analytics helpers: several helper signatures are now explicit, cache/progress utilities are better typed, HockeyTech config keys no longer accept `None` silently, and analytics return types now match the data actually produced.
- `mypy scrapernhl` now passes again. The modern/core surface was tightened directly, while the highly dynamic legacy NHL implementation files were isolated behind a narrow mypy override so type-checking can stay green without pretending those parsers are fully typed.
- `HockeyScraper('nhl')` now exposes async wrappers for the existing legacy NHL pipeline: `html_pbp_async()`, `shifts_async()`, and `scrape_game_async()`. This makes the already-implemented async HTML/game paths available through the unified client API instead of requiring direct legacy imports.
- Cache read/write failures are now logged at `WARNING` level instead of being silently swallowed. Corrupt cache files and permission errors will appear in logs so they are not invisible to callers.
- `_time_to_seconds()` now logs a `WARNING` (including the bad value) when a time string cannot be parsed, instead of returning `None` silently and leaving `NaN` in the DataFrame with no indication of why.
- `roster()` now logs a `WARNING` when a non-numeric team code cannot be resolved to a numeric ID via bootstrap data (e.g. because bootstrap is empty or the code is invalid). Previously the raw string was forwarded to the API, producing an opaque error.
- Bootstrap fetch failures for non-NHL leagues are now logged at `WARNING` level. Previously `_fetch_bootstrap_on_init()` swallowed all exceptions silently, leaving metadata empty with no signal to the caller.
- Non-current-season bootstrap fetch failures in `_get_season_bootstrap()` are now logged at `WARNING` level before falling back to current-season metadata. Previously the fallback was silent, producing subtly wrong team/division enrichment for historical seasons.
- Failed gap-season probes in `_scan_gap_seasons()` (QMJHL/WHL playoff season discovery) are now logged at `DEBUG` level. Previously every exception was swallowed silently, making invisible playoff seasons impossible to diagnose.
- `play_by_play()`, `player_stats()`, `schedule()`, `roster()`, and `standings()` now validate the `season` / `season_id` argument via `validate_season()`. Passing an NHL-format season ID (e.g. `20242025`) to a non-NHL scraper now raises `ValueError` immediately instead of silently issuing a malformed API request.
- Schedule DataFrames for non-NHL leagues no longer silently drop the `attendance` column. A stray tab character in the `_format_hockeytech_schedule` rename map (`"row.attendance\t"`) prevented the column from ever being matched.
- The disk cache now detects legacy v1 JSON entries on read, logs a warning, and clears them instead of silently ignoring stale files after the msgpack migration.
- Added direct unit coverage for NHL legacy strength segment construction and per-second strength expansion so the optimized helpers keep the same output contract.
- Added unit coverage for the NHL legacy sweater-number lookup helpers used by on-ice player/name mapping.

## [0.3.2] - 2026-03-07

### Fixed

- Strength labels for the alphabetically second team in analytics functions — `on_ice_stats_by_player_strength()`, `toi_by_player_and_strength()`, `combo_on_ice_stats()`, `combo_on_ice_stats_both_teams()`, and `team_strength_aggregates()` now correctly use the focus team's perspective for strength labels. Previously the second alphabetical team always received the mirror of the home team's label (e.g. `"5v4"` instead of `"4v5"` for a penalized away team killing off a penalty)
- `urllib3` minimum version bumped to `2.0.7` (was `2.0.0`) to fix chunked HTTP response truncation causing silently incomplete PBP data
- `pandas` dependency updated to `>=2.2.3` for NumPy 2.x compatibility
- README: corrected PWHL's full name from "Provincial" to "Professional" (Professional Women's Hockey League)

## [0.3.1] - 2026-03-06

### Fixed

- `gameStrength` on ON/OFF shift events was always from the home team's perspective; now uses the changing player's team perspective (`"4v5"` for an away player killed off, not `"5v4"`)
- `home_strength` and `away_strength` PBP columns were swapped for away-team events (contained the away team's value and home team's value respectively); now always reflect the actual home and away team regardless of which team owns the event
- `parse_schedule` raised `IndexError` when the API returned a response with empty sections (e.g. a team with no scheduled games in the requested season)
- Zone start qualifier assignment in `scrape_game` could crash with a pandas length-mismatch error when two faceoff events shared the exact same elapsed second in the same period; faceoffs are now deduplicated before the merge

## [0.3.0] - 2026-03-05

This is a major rewrite. The package is now a single unified client for all six leagues with a clean, consistent API.

### Added
- **Unified `HockeyScraper` client** — one class for all six leagues (`nhl`, `ahl`, `pwhl`, `ohl`, `whl`, `qmjhl`) via `from scrapernhl import HockeyScraper`
- **`scrape()` functional API** — top-level one-liner: `scrape('ahl', 'pbp', game_id=1027781)`
- **Parse → transform → enrich pipeline** — `parsers.py`, `transform.py`, `urls.py`, `utils.py`, `enrichment.py` as the internal supporting layer
- **`url_for(data_type, **kwargs)`** — inspect the URL for any endpoint without making a network request
- **`fetch_raw(data_type, **kwargs)`** — return the unprocessed API response, bypassing all parsing
- **`endpoints.md`** — wire-format API reference documenting every URL, parameter, and response shape for all six leagues
- **GitHub Actions CI** — ruff lint + pytest on Python 3.10, 3.11, and 3.12 on every push and PR; integration tests skipped in CI
- **New unified notebooks** — `01_getting_started.ipynb`, `02_nhl_data.ipynb`, `03_other_leagues.ipynb`, `04_advanced_features.ipynb`
- **`api_notebook.ipynb`** — comprehensive, runnable API reference notebook covering every public method
- **Comprehensive pytest suites** — `test_client.py`, `test_endpoints.py`, `test_all_non_nhl_leagues.py` (501 tests)
- **`tracking_dict_to_df(frames)`** exported at top level — converts goal-replay sprite frames to a tidy DataFrame with rink coordinates

### Changed
- **Minimum Python version raised to 3.10** (was 3.9)
- **Optional dependencies restructured** — `xgboost`, `seaborn`, `jupyterlab`, and `playwright` moved out of the default install into `[analytics]` and `[notebooks]` extras; `pip install scrapernhl` now installs ~50 MB instead of ~650 MB
- **CLI unified** — single `scrapernhl <league> <data_type> [options]` interface replaces the old league-specific subcommand structure
- **Bootstrap data lazy-loaded** — non-NHL scrapers fetch bootstrap on first access rather than eagerly on init, improving cold-start time

### Removed
- All league-specific top-level modules (`scrapernhl.ahl`, `scrapernhl.pwhl`, `scrapernhl.ohl`, `scrapernhl.whl`, `scrapernhl.qmjhl`) — use `HockeyScraper('<league>')` instead
- `engineer_xg_features()` and `predict_xg()` — use `on_ice_stats()` and `team_strength_aggregates()` directly on the PBP DataFrame
- Visualization module (`visualization.py`)
- Old league-specific notebooks (01–10 in `archive/`)

### Migration Guide
```python
# 0.1.x (old)
from scrapernhl.ahl.scrapers import scrapeSkaterStats, scrapeStandings
from scrapernhl.nhl.scraper import scrapeGame

stats     = scrapeSkaterStats(season=90)
standings = scrapeStandings()
game      = scrapeGame(2023020001, include_tuple=True)

# 0.3.0 (new)
from scrapernhl import HockeyScraper

ahl = HockeyScraper('ahl')
nhl = HockeyScraper('nhl')

stats     = ahl.player_stats(season=90, position='skaters')
standings = ahl.standings()
game      = nhl.scrape_game(2023020001)
```

## [0.1.5] - 2026-01-11

### Fixed
- Fixed WHL and OHL teams scrapers to use bootstrap data instead of broken `teamsForSeason` API endpoint
- Fixed OHL career stats function to handle empty DataFrames correctly
- Fixed PWHL scrape_game test to use correct column name ('game_id' instead of 'id')
- Fixed test_reorganization.py pytest warnings by removing return statements from test functions
- Fixed WHL, OHL, QMJHL goalie stats to correctly use `position='goalies'` parameter
- Fixed QMJHL goalie stats to use `view='players'` instead of non-existent `view='goalies'`
- Fixed AHL and PWHL teams API response handling for both dict and list responses

### Added
- Comprehensive test suite for multi-league scrapers (AHL, PWHL, OHL, WHL, QMJHL)
- Notebook scrape function tests to ensure DataFrame output
- Career stats tests across all HockeyTech leagues
- Goalie stats validation tests

### Changed
- Career stats functions in OHL, WHL, QMJHL now properly parse nested JSON structure
- Updated notebooks 05-09 to use DataFrame-based scraper functions

### Documentation
- Added CAREER_STATS_FIX.md documenting career stats improvements
- Added GOALIE_STATS_FIX.md documenting goalie stats fixes
- Added NOTEBOOK_ERRORS_LOG.md tracking notebook validation issues
- Added TEST_RESULTS.md documenting test suite results

## [0.1.4] - 2024

### Added
- Multi-league support: PWHL, AHL, OHL, WHL, QMJHL
- Comprehensive scraper modules for 5 HockeyTech leagues
- Complete coverage: Schedule, teams, standings, player stats, rosters
- Unified interface across all leagues
- DataFrame output with pandas/polars support
- Play-by-Play scrapers with enhanced cleaning
- Built-in TTL-based caching for all scrapers
- Rate limiting (2 req/sec enforcement)

### Changed
- Modular architecture with fast imports (~100ms)
- Professional error handling, logging, and progress bars
- Flexible output formats: CSV, JSON, Parquet, Excel

### Documentation
- Multi-league API framework documentation
- Jupyter notebooks for each league (05-09)

## [0.1.3] - 2024

### Added
- Expected Goals (xG) modeling functionality
- Advanced analytics: Corsi, Fenwick, scoring chances
- TOI and zone start calculations

### Fixed
- Various bug fixes and performance improvements

## [0.1.2] - 2024

### Added
- Command-line interface improvements
- Enhanced player statistics scraping
- Game log functionality

### Fixed
- API endpoint updates
- Data parsing improvements

## [0.1.1] - 2024

### Added
- Initial draft data scraping
- Player profile functions
- Team roster scraping

### Fixed
- Schedule parsing issues
- Team data validation

## [0.1.0] - 2024

### Added
- Initial release
- Core NHL data scraping functionality
- Game data with play-by-play
- Team and schedule scrapers
- Standings functionality
- Basic player stats
- Python API and CLI interface

[Unreleased]: https://github.com/maxtixador/scrapernhl/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/maxtixador/scrapernhl/compare/v0.1.5...v0.3.0
[0.1.5]: https://github.com/maxtixador/scrapernhl/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/maxtixador/scrapernhl/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/maxtixador/scrapernhl/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/maxtixador/scrapernhl/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/maxtixador/scrapernhl/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/maxtixador/scrapernhl/releases/tag/v0.1.0
