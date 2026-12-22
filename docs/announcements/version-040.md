---
title: Version 0.4.0
date: 2026-04-09
categories: ["announcements"]
---

# ANNOUNCEMENT: Version 0.4.0 Released
*0.4.0: April 15th, 2026*

Bonjour mes amis!

Today is an exciting day for `scrapernhl` as we release version `0.4.0`, the culmination of weeks of work to strengthen our architecture, unify our API, and expand our replay analysis capabilities! This release includes a major internal refactor to clarify package structure and ownership, a new public API contract layer with explicit schema validation, and a significant upgrade to the NHL goal replay workflow that adds richer context and more direct notebook usability.

I want to make it easier for everyone to get value out of the replay data, whether you're a notebook user looking for quick insights or a batch user building out a training dataset. The new replay helpers and enriched PBP context should make it much easier to jump right into analysis without needing to manually join or clean the data first.

## Replay Analysis Upgrade

This release expands the NHL goal replay workflow from a raw tracking utility into a more complete notebook analysis surface.

## What's New

- Unified collection workflows now cover larger data and ML use cases better:
  - `scrape_multiple_games(..., return_errors=True)` returns a structured result envelope with `data`, `errors`, and `missing`
  - `play_by_play_async()` and `scrape_multiple_games_async()` add async collection paths to the unified client
  - current-season resolution now prefers lazy API/bootstrap discovery over stale hardcoded defaults when data is available
- Dataset and ML contracts are stronger:
  - formal schema and manifest objects now live in `scrapernhl.schema`
  - all public `HockeyScraper` DataFrame-returning methods now normalize to a consistent `snake_case` surface
  - `engineer_xg_features()` now stamps a feature-schema version and accepts unified event columns more safely
  - bundle/training workflows now carry more explicit schema and lineage metadata
  - bundle exports now persist the active table schema versions, and legacy JSON cache files are auto-cleared with a warning during the msgpack cache transition
  - frozen NHL/replay/HockeyTech fixtures now back the schema and training-contract layer
  - `GameBundle.validate_tables()` adds strict contract checks without breaking partial bundle assembly
- NHL internals are more modular:
  - HTML play-by-play fetching/parsing now lives in `scrapernhl.nhl.html_pbp`
  - HTML shift-report fetching/parsing now lives in `scrapernhl.nhl.html_shifts`
  - roster-report parsing now lives in `scrapernhl.nhl.html_rosters`
  - NHL compatibility constants and helper utilities now live in `scrapernhl.nhl.utils`
  - `scrapernhl.nhl.game_pipeline` now depends on those canonical modules directly instead of routing back through `legacy_engine.py`
  - endpoint wrapper functions now live in `scrapernhl.nhl.compat`, while `scrapernhl.nhl.legacy_engine` is preserved only as a backward-compatible import alias
- Notebook and batch ergonomics improved:
  - `list_feature_sets()` and `list_targets()` expose the runtime registry surface directly
  - `benchmark_historical_engines()` and `benchmark_feature_engines()` make pandas vs Polars decisions measurable in notebooks
  - score-state feature generation is now available as its own top-level helper
  - `TrainingDataset.to_parquet()` / `TrainingDataset.from_parquet()` make manifest-backed ML artifacts portable across notebooks, marimo apps, and batch jobs
  - `HockeyScraper.scrape_training_dataset()` and `scrape_training_dataset_async()` now bridge directly from game IDs to reproducible training artifacts
- `HockeyScraper('nhl').goal_replay_df()` now adds richer replay context:
  - roster metadata like player name, position, and sweater number
  - matched play metadata like `event_id`, `event_type`, `goal_strength`, `shot_type`, and scores
  - team-side context like `entity_team`, `event_team`, `is_home_team`, and `is_event_team`
  - attacking-direction and zone context like `event_team_attacking_side`, `entity_attacking_side`, `event_team_zone`, and `entity_zone`
- `HockeyScraper('nhl').goal_replay_with_pbp()` joins replay rows back to the play-by-play event table by `event_id`.
- `HockeyScraper('nhl').goal_replay_summary()` collapses a replay clip to one row per entity with start/end position, travel distance, speed, and time-to-goal style metrics.
- Top-level helpers are now easier to use in notebooks:
  - `tracking_dict_to_df()`
  - `join_tracking_with_pbp()`
  - `summarize_tracking_df()`

## On-Ice Player Columns

Play-by-play DataFrames now include flat per-slot columns for every player on ice, for both home and away teams:

- `home_id_1` … `home_id_6` — player IDs
- `home_full_name_1` … `home_full_name_6` — full names
- `home_position_1` … `home_position_6` — position codes (`C`, `L`, `R`, `D`, `G`)
- Same set of columns for `away_*`

A new `game_pbp()` shorthand lets you access the enriched PBP table directly:

```python
nhl = HockeyScraper("nhl")
pbp = nhl.game_pbp(2025020004)

# All on-ice columns are ready — no bundle unwrapping needed
print(pbp[["home_full_name_1", "home_position_1", "away_full_name_1", "away_position_1"]].head())
```

The full `GameBundle` is still available via `scrape_game_bundle()` when you need `shifts`, `rosters`, `matrix`, or `strengths` alongside PBP.

Public NHL analytics helpers now resolve canonical `game_pbp()` columns first instead of expecting legacy `Event` / `typeDescKey` inputs, and the draft surface now includes `central_scouting_rankings()` for the official NHL draft rankings API.

## Notebook Workflow

```python
from scrapernhl import HockeyScraper

nhl = HockeyScraper("nhl")
pbp = nhl.play_by_play(2023020001)
goal_url = pbp.loc[pbp["ppt_replay_url"].notna(), "ppt_replay_url"].iloc[0]

tracking = nhl.goal_replay_df(goal_url)
tracking_with_event = nhl.goal_replay_with_pbp(goal_url, pbp=pbp)
summary = nhl.goal_replay_summary(goal_url)
```

## Documentation Updates

- `README.md` now shows the replay-analysis workflow.
- `docs/api.md` documents the new replay helpers and top-level transform functions.
- `docs/examples/advanced.md` includes replay + PBP join and replay summary examples.
- `notebooks/02_nhl_data.ipynb`, `notebooks/04_advanced_features.ipynb`, and `docs/api_notebook.ipynb` now demonstrate the new replay helpers directly.


## What's Next?

Upcoming work will focus on:

- Adding more leagues (e.g. NCAA, European leagues) and more endpoints (e.g. injuries, transactions)
- Adding more features and transformation functions -- to support more advanced analytics use cases out of the box
- Rate-limit handling improvements and smarter retry logic
- Expanded NHL draft scraping (pick details, etc.)
- Cross-league player matching utilities (e.g. map a QMJHL prospect to their NHL draft slot)
- Performance improvements for large multi-game batch scrapes
- Continued documentation and notebook improvements

---

## Resources

- **Documentation**: [maxtixador.github.io/scrapernhl](https://maxtixador.github.io/scrapernhl/)
- **API Reference**: [api.md](../api.md)
- **Endpoints Reference**: [endpoints.md](https://github.com/maxtixador/scrapernhl/blob/master/endpoints.md)
- **Examples**: [Jupyter Notebooks](https://github.com/maxtixador/scrapernhl/tree/master/notebooks/)
- **Changelog**: [CHANGELOG.md](https://github.com/maxtixador/scrapernhl/blob/master/CHANGELOG.md)

---

## Thank You

Thank you to everyone who uses ScraperNHL! Your support, feedback, and contributions have been invaluable in shaping the direction of this project. A special shoutout to everyone who contributed code, opened issues, or shared feedback during the development of this release. Your help in testing the new features and providing feedback on the API has been crucial in making this release possible.

If you run into any issues or have suggestions, please open an issue on
[GitHub](https://github.com/maxtixador/scrapernhl/issues).

Now that the scraper is leaner and more robust, I will focus on using it for my own analysis and building out more advanced features. You can read my analysis on my blog [HabsBrain.com](https://habsbrain.com) and follow me on Bluesky [@HabsBrain.com](https://bsky.app/profile/habsbrain.com) or Twitter/X [@maxtixador](https://x.com/maxtixador) for updates. If you need hockey analysis consulting or custom data solutions, or just want to chat hockey analytics, feel free to reach out!

Happy scraping!

---

**Full Changelog**: [v0.1.5...v0.4.0](https://github.com/maxtixador/scrapernhl/compare/v0.1.5...v0.4.0)