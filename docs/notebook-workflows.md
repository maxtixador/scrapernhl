# Notebook Workflows

This page is the practical guide for interactive use in Jupyter and marimo. The goal is to make it obvious which function to call first, what shape it returns, and when to move to the next layer.

## Start With The Smallest Useful Surface

Use the simplest function that matches the question you are answering.

| Need | Recommended function | Why |
| --- | --- | --- |
| One game, cross-league event table | `HockeyScraper.play_by_play()` | Fastest path, unified schema, good for filtering and charts |
| One NHL game, richer event context | `HockeyScraper.game_pbp()` | NHL-only, cleaner analysis columns, better event context |
| One NHL game, full legacy-strength pipeline | `HockeyScraper.scrape_game()` | Includes richer on-ice / shift-derived assembly |
| Stable multi-table NHL artifact | `HockeyScraper.scrape_game_bundle()` | Best for reproducible analysis and ML pipelines |
| Goal replay tracking rows | `HockeyScraper.goal_replay_df()` | Event + roster + team-side + coordinate context in one table |
| Replay rows joined back to event table | `HockeyScraper.goal_replay_with_pbp()` | Best when you want replay + event metadata together |
| Replay entity summaries | `HockeyScraper.goal_replay_summary()` | One row per tracked entity for quick exploration |
| Many NHL games, strength/on-ice aggregates | `HockeyScraper.historical_pbp_analytics()` | Correct per-game aggregation then concatenation |
| Reproducible modeling artifact | `HockeyScraper.scrape_training_dataset()` | Features, targets, and manifest together |

## Canonical Public DataFrame Rules

For public `HockeyScraper` methods that return a `DataFrame`, assume:

- columns are `snake_case`
- names are intended for notebooks, docs, and downstream code
- the output validates against a named public schema

Examples:

- `play_by_play()` returns columns like `game_id`, `event`, `period`, `time_seconds`
- `game_pbp()` returns columns like `game_id`, `event_type`, `time_in_period`, `home_score`, `away_score`
- `goal_replay_df()` returns columns like `event_id`, `full_name`, `x`, `y`, `raw_x`, `raw_y`

Do not build notebook code around internal bundle names unless you are intentionally working with `GameBundle.tables`.

## Recommended Interactive Patterns

### Pattern 1: One game, one table

```python
from scrapernhl import HockeyScraper

nhl = HockeyScraper("nhl")
pbp = nhl.game_pbp(2025020177)

pbp[[
    "event_type",
    "period",
    "time_in_period",
    "event_team",
    "home_score",
    "away_score",
    "score_diff_for",
]].head()
```

Use this when you are exploring one game manually and want a clean event table.

### Pattern 2: One game, replay analysis

```python
goal_url = pbp.loc[pbp["ppt_replay_url"].notna(), "ppt_replay_url"].iloc[0]

tracking = nhl.goal_replay_df(goal_url)
tracking_with_pbp = nhl.goal_replay_with_pbp(goal_url, pbp=pbp)
summary = nhl.goal_replay_summary(goal_url)
```

Use `goal_replay_df()` first. Move to `goal_replay_with_pbp()` only when you need event-table context on every frame row.

### Pattern 3: Stable artifact before modeling

```python
bundle = nhl.scrape_game_bundle(2025020177)
bundle.validate_tables()

pbp = bundle.tables["pbp"]
shifts = bundle.tables["shifts"]
rosters = bundle.tables["rosters"]
```

Use this when you need reproducibility, Parquet export, or a stable ML preprocessing entry point.

### Pattern 4: Training dataset

```python
training = nhl.scrape_training_dataset(
    [2025020177, 2025020178],
    feature_sets=["event_features", "score_state_features"],
    target="next_event_is_goal",
)

training.features.head()
training.target.head()
training.manifest.to_dict()
```

Use this when you want a feature matrix plus target labels with manifest-backed reproducibility.
PBP-derived feature sets retain one row per input PBP row, including shift rows
without event IDs. In bundle PBP, `game_pbp()`, and event features, shift
clock durations are exposed as `shift_duration`; `duration` retains numeric
event durations such as penalty minutes. This keeps those different quantities
separate in Polars and Parquet exports.

## What To Avoid In Notebooks

- Do not mix `play_by_play()` and internal `GameBundle` table schemas without checking which naming contract you are using.
- Do not concatenate multiple games and then run single-game NHL TOI helpers on the combined frame.
- Do not rely on deprecated compatibility aliases like `scrape_pbp()` or `scrape_game_pbp()` for new notebook code.

## Notebook Order

Use the notebooks in this order:

1. `01_getting_started.ipynb`
2. `02_nhl_data.ipynb`
3. `03_other_leagues.ipynb`
4. `04_advanced_features.ipynb`
5. `05_canonical_workflows.ipynb`

The fifth notebook is the shortest path from public scraping functions to reproducible dataset and replay workflows.
