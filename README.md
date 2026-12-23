# ScraperNHL

**Scrape and analyze hockey data from 6 leagues with one unified API.**

[![PyPI version](https://img.shields.io/pypi/v/scrapernhl)](https://pypi.org/project/scrapernhl/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-mkdocs-blue)](https://maxtixador.github.io/scrapernhl/)

ScraperNHL provides play-by-play events, player stats, schedules, rosters, and standings for the NHL, AHL, PWHL, OHL, WHL, and QMJHL — all returned as pandas DataFrames, all from the same interface.

NHL support goes further with an advanced analytics pipeline: time-on-ice matrices, shift-level analysis, on-ice shot/Corsi/Fenwick stats, and per-60 rates.

---

## Supported Leagues

| League | Key | Season format | Example season ID |
|--------|-----|---------------|----------------|
| National Hockey League | `nhl` | `YYYYYYYY` | `20252026` |
| American Hockey League | `ahl` | integer | `90` |
| Professional Women's Hockey League | `pwhl` | integer | `8` |
| Ontario Hockey League | `ohl` | integer | `83` |
| Western Hockey League | `whl` | integer | `289` |
| Quebec Major Junior Hockey League | `qmjhl` | integer | `211` |

Season IDs change over time. When omitted, season-based methods select the latest
regular season in league metadata (the latest started NHL season); if metadata
is unavailable they log a warning and use the configured fallback. For a known
historical season, pass its ID explicitly. Play-by-play accepts `season_id`
for historical overtime rules.

---

## Installation

```bash
pip install scrapernhl

# Parquet round-trips and pandas/Polars interoperability
pip install "scrapernhl[parquet]"

# Notebook tools, including tqdm for progress bars
pip install "scrapernhl[notebooks]"

# Disable Rich output in CLI workflows when you want plain terminal output
scrapernhl --no-rich teams
```

From source (latest dev):

```bash
git clone https://github.com/maxtixador/scrapernhl.git
cd scrapernhl
pip install -e .
```

For a development environment managed by [uv](https://docs.astral.sh/uv/):

```bash
uv sync --extra dev --extra notebooks
```

Select the project's `.venv` as your notebook kernel. Packages installed outside
the project dependencies may be removed by a later `uv sync`.

**Requirements:** Python 3.10+. CI is configured to test Python 3.10–3.15 on
Linux, macOS, and Windows. See `pyproject.toml` for the full dependency list.

---

## Two Ways to Use It

### 1. Functional API — one-liners for everything

```python
from scrapernhl import scrape

# Play-by-play — works for all 6 leagues
pbp = scrape('nhl',   'pbp', game_id=2023020001)
pbp = scrape('ahl',   'pbp', game_id=1027781)
pbp = scrape('qmjhl', 'pbp', game_id=31909)
pbp = scrape('ohl',   'pbp', game_id=28150)
pbp = scrape('whl',   'pbp', game_id=1022126)
pbp = scrape('pwhl',  'pbp', game_id=210)

# Player stats
skaters = scrape('ahl',   'stats', season=90, position='skaters')
goalies = scrape('ohl',   'stats', season=83, position='goalies')
skaters = scrape('nhl',   'stats', team='MTL', season=20232024, position='skaters')

# Schedule, roster, standings
schedule  = scrape('whl',  'schedule',  season=289)
schedule  = scrape('nhl',  'schedule',  team='MTL', season=20232024)
roster    = scrape('nhl',  'roster',    team='MTL', season=20232024)
standings = scrape('qmjhl','standings', season=211)
standings = scrape('nhl',  'standings', date='2024-04-18')  # NHL standings as of this date

# Teams and seasons
teams   = scrape('nhl', 'teams')              # active NHL teams
teams   = scrape('ahl', 'teams', season=90)   # AHL teams for a season
seasons = scrape('ahl', 'seasons')
```

### 2. Object-Oriented API — more control

```python
from scrapernhl import HockeyScraper

s = HockeyScraper('ahl')

pbp      = s.play_by_play(game_id=1027781)
skaters  = s.player_stats(season=90, position='skaters')
goalies  = s.player_stats(season=90, position='goalies')
schedule = s.schedule(season=90)               # team='all' by default
roster   = s.roster(team='390', season=90)     # team ID from bootstrap data
standing = s.standings(season=90)
teams    = s.teams_by_season(season=90)
seasons  = s.seasons('all')                    # 'all', 'regular', or 'playoff'

# Convenience aliases — same result, different names
s.scrape_pbp(game_id=1027781)
s.scrape_skaters()
s.scrape_goalies()
s.scrape_schedule()
s.scrape_roster(team='390')
s.scrape_standings()

# Scrape multiple games and get one concatenated DataFrame
df = s.scrape_multiple_games([1027781, 1027779], max_retries=2, retry_delay=1.0)

# Or ask for a structured result envelope with failures/missing games
result = s.scrape_multiple_games([1027781, 1027779], return_errors=True)
print(result.errors)

# Async collection is available too
# df = await s.play_by_play_async(1027781)
# batch = await s.scrape_multiple_games_async([1027781, 1027779], max_retries=2, retry_delay=1.0)

# Older Rich-emitting helpers can be silenced explicitly in notebooks/scripts
# stats = scrapeMultiplePlayerStats([8478402, 8479318], use_rich=False)
```

---

## League Metadata (non-NHL)

Bootstrap data is fetched on first metadata access for a non-NHL scraper. Use it to look up valid team IDs and season IDs before making other calls.

```python
s = HockeyScraper('ahl')

s.teams                          # list of team dicts
s.current_season_id              # '90'
s.get_teams(include_all=False)   # excludes the "All Teams" placeholder
s.get_team_by_id('390')          # dict with id, name, team_code, logo, ...
s.get_team_by_code('ABB')
s.get_seasons('regular')         # list of season dicts; also 'playoff', 'all'
s.get_current_season()           # dict for the current season
s.get_conferences()
s.get_divisions()
s.get_positions()
s.get_league_metadata()          # league name, short_name, code, logo
s.is_playoffs_active()           # True during playoff season
s.is_bilingual()                 # True for QMJHL (has French translations)

# Raw bootstrap dict
data = s.bootstrap(season='90', page_name='scorebar')
```

---

## NHL-Specific Methods

The following are only available on `HockeyScraper('nhl')` and raise `NotImplementedError` for other leagues.

```python
from scrapernhl import HockeyScraper

nhl = HockeyScraper('nhl')
pbp = nhl.play_by_play(2023020001)
goal_url = pbp.loc[pbp['ppt_replay_url'].notna(), 'ppt_replay_url'].iloc[0]

tracking = nhl.goal_replay_df(goal_url)
tracking_with_event = nhl.goal_replay_with_pbp(goal_url, pbp=pbp)
summary = nhl.goal_replay_summary(goal_url)
features = nhl.goal_replay_features(goal_url)
bundle = nhl.scrape_game_bundle(2023020001)
historical = nhl.scrape_historical_dataset([2023020001, 2023020002])
analytics = nhl.game_pbp_analytics(2023020001)
score_toi = analytics.toi_by_player_and_score_state
```

All public `HockeyScraper` DataFrame-returning methods now use `snake_case` column names. That includes NHL replay, draft, schedule, standings, `play_by_play()`, and `game_pbp()` outputs.

`goal_replay_df()` now returns replay rows that are ready for notebook analysis:
- player metadata like `full_name`, `position_code`, and `sweater_number`
- event and game context like `event_id`, `event_type`, `goal_strength`, `game_date`, and `home_team`
- team-side and direction context like `entity_team`, `entity_zone`, `event_team_zone`, and `event_team_attacking_side`
- both coordinate systems: original sprite coordinates in `raw_x` / `raw_y`, and PBP-aligned feet coordinates in `x` / `y` (`rink_x` / `rink_y` remain explicit aliases)

For PBP-driven NHL analysis, you can now go directly from `game_pbp()` to the older strength/on-ice tables:

```python
pbp = nhl.game_pbp(2025020004)
tables = nhl.pbp_analytics_tables(pbp, combo_n_team=2, combo_m_opp=0)

tables.toi_by_player_and_strength.head()
tables.toi_by_player_and_score_state.head()  # includes score_diff + tied/leading/trailing
tables.team_strength_aggregates.head()
tables.team_strength_score_state_aggregates.head()      # raw split by score_diff + score_state
tables.score_adjusted_team_strength_aggregates.head()   # explicit weighted tied-state view
```

For historical aggregation across many games:

```python
historical_tables = nhl.historical_pbp_analytics(
    [2025020004, 2025020005, 2025020006],
    combo_n_team=2,
    combo_min_toi=30,
)

historical_tables.toi_by_player_and_strength.head()
historical_tables.toi_by_player_and_score_state.head()
historical_tables.score_adjusted_team_strength_aggregates.head()
```

`game_pbp()` itself is also cleaner now for notebook work. In addition to the raw event/score/on-ice fields, it now includes transparent derived context columns such as:
- canonical public event labels like `event_type`, `event_description`, and `event_number`
- `score_diff_for`, `score_state`
- `previous_event`, `previous_event_team`, `previous_event_same_team`
- `seconds_since_last_event`, `distance_from_last_event`, `event_speed_from_last_event`
- `is_shot_attempt`, `is_unblocked_shot_attempt`, `is_shot_on_goal`, `is_rebound`
- `shot_distance_ft`, `shot_angle_deg`, `shot_danger_tier`, `is_high_danger`

Temporary assembly-only columns such as `teamId_`, `merge_idx`, `timeRemaining_api`, `typeCode_1`, and the old `event_api` label are now removed from the public `game_pbp()` output.

The older `Event`, `Per`, and `Time` columns are still present as compatibility aliases for older NHL analytics helpers, but new code should target `event_type`, `period`, and `time_in_period`.

These are notebook-friendly approximations inspired by common public analytics workflows, not attempts to exactly reproduce any one vendor model.

For notebook workflows, the top-level helpers are also exported directly:

```python
from scrapernhl import (
    DatasetManifest,
    FeatureSetSpec,
    GameBundle,
    TrainingDataset,
    TargetSpec,
    benchmark_feature_engines,
    benchmark_historical_engines,
    build_training_dataset,
    build_replay_feature_frame,
    build_score_state_feature_frame,
    join_tracking_with_pbp,
    list_feature_sets,
    list_targets,
    summarize_tracking_df,
    tracking_dict_to_df,
)
```

For larger workflows, `scrape_game_bundle()` returns a stable multi-table artifact with
tables like `pbp`, `shifts`, `rosters`, `matrix`, and `strengths`, and `GameBundle`
can be written to Parquet for downstream warehouse or ML pipelines.

For cross-game work, `scrape_historical_dataset()` can concatenate bundle tables into one
historical table, and `build_event_feature_frame()` / `build_historical_feature_frame()`
provide a starting point for ML-oriented feature generation beyond replay-only data.
`build_training_dataset()` now adds versioned feature-set / target manifests for reproducible
ML dataset builds.

For interactive usage, the recommended reading order is:

1. `notebooks/01_getting_started.ipynb`
2. `notebooks/02_nhl_data.ipynb`
3. `notebooks/04_advanced_features.ipynb`
4. `notebooks/05_canonical_workflows.ipynb`

The dedicated notebook workflow guide is also documented in [docs/notebook-workflows.md](docs/notebook-workflows.md).

```python
# Inspect the registered feature/target surfaces
print([spec.name for spec in list_feature_sets()])
print([spec.name for spec in list_targets()])

# Validate required columns and opt in to core data-quality checks
bundle.validate_tables(strict=True)

# Benchmark dataset-level engines before choosing a bulk workflow
print(benchmark_historical_engines([bundle], table="pbp"))
print(benchmark_feature_engines([bundle], include_replay=True))

# Or build directly from game IDs through the client facade
training = nhl.scrape_training_dataset(
    [2023020001, 2023020002],
    feature_sets=["event", "score_state"],
    target="next_event_is_goal",
)
training.to_parquet("artifacts/training_dataset")

# Round-trip later in a notebook or marimo app
loaded = TrainingDataset.from_parquet("artifacts/training_dataset")
print(loaded.manifest["target"])

# Other sequence-style baseline targets are available too
# target="is_rush_attempt"
# target="score_state_change"
```

Strict quality validation rejects empty tables, missing required values, invalid
numeric values, invalid core identifiers, negative scores/times, and inconsistent
score differences when team context is available. These are core checks, not a
complete guarantee of correctness. Schema normalization logs and preserves a
numeric column containing malformed values, so strict validation can identify
them after bundle construction. In NHL game PBP, strict validation allows
missing periods for pregame-start, pregame-end, and anthem events.

### Play-by-Play Sources

```python
nhl = HockeyScraper('nhl')

# Three different PBP sources for the same game
json_pbp = nhl.scrape_plays(2023020001)    # JSON API — fastest
html_pbp = nhl.html_pbp(2023020001)        # HTML report — includes faceoff zone, shot type
full_pbp = nhl.scrape_game(2023020001)     # Merged pipeline (HTML + JSON) — most complete

# Raw dict from the JSON API
data = nhl.get_game_data(2023020001)

# With include_tuple=True, scrape_game returns a GameResult namedtuple
# (pbp_df, shifts_df, html_pbp_df, home_team, away_team)
result = nhl.scrape_game(2023020001, include_tuple=True)
pbp, shifts, html, home, away = result
```

### Shifts, Stats, Standings

```python
shifts = nhl.shifts(2023020001)

nhl.team_stats(team='MTL', season=20232024, session=2, goalies=False)
# session: 1=preseason, 2=regular season, 3=playoffs

nhl.standings_by_date('2024-01-15')
nhl.standings_by_date()           # defaults to Jan 1 of the previous year
```

### Teams and Draft

```python
# Three team data sources
nhl.scrape_teams(source='calendar')    # active teams from the schedule calendar
nhl.scrape_teams(source='franchise')   # franchise list with first/last season
nhl.scrape_teams(source='records')     # records API — includes logos, conference, division

# Draft
nhl.draft(year=2024, round='all')      # all rounds
nhl.draft(year=2023, round=1)          # single round
nhl.draft_records(year=2024)           # records API — more player detail
nhl.team_draft_history(franchise=1)    # all picks for one franchise (1 = NJD)
nhl.central_scouting_rankings(2026, category=1)                        # North American skaters
nhl.central_scouting_rankings(2026, category='international-goalie')   # same endpoint, named category
```

`central_scouting_rankings()` now uses the real NHL API endpoint: `/v1/draft/rankings/{year}/{category}`.
Category meanings are:
- `1`: `north-american-skater`
- `2`: `international-skater`
- `3`: `north-american-goalie`
- `4`: `international-goalie`

---

## NHL Analytics Pipeline

`scrape_game` is the starting point. It merges HTML and JSON PBP into one enriched DataFrame with on-ice player lists, strength state, zone starts, and shot coordinates.

```python
nhl = HockeyScraper('nhl')

# Step 1: Get game data
pbp    = nhl.scrape_game(2023020001)
shifts = nhl.shifts(2023020001)

# Step 2: Player-by-second matrix and strength states
matrix    = nhl.seconds_matrix(pbp, shifts)
strengths = nhl.strengths_by_second(matrix)

# Step 4: Time-on-ice by strength
toi = nhl.toi_by_strength_all(matrix, strengths)
toi = nhl.toi_by_strength_all(matrix, strengths, in_seconds=True)

# Step 5: Pairwise shared TOI
teammates = nhl.shared_toi_teammates(matrix, strengths)
opponents = nhl.shared_toi_opponents(matrix, strengths)

# Step 5: On-ice shot/goal stats
player_stats = nhl.on_ice_stats(pbp)
player_stats = nhl.on_ice_stats(pbp, include_goalies=True, rates=True)  # per-60 rates

# Combination stats (e.g. all 2-player pairs for MTL)
combos = nhl.combo_on_ice_stats(pbp, focus_team='MTL', n_team=2, m_opp=0)

# Team-level aggregates by strength state
team_agg = nhl.team_strength_aggregates(pbp, rates=True)

# On-ice player columns: choose long (tidy) or wide (numbered) format
long_df = nhl.build_on_ice_long(pbp)
wide_df = nhl.build_on_ice_wide(pbp, max_skaters=6, include_goalie=True)

# Shift events table (ON/OFF events from the shifts DataFrame)
shift_events = nhl.build_shifts_events(shifts)
```

---

## Command-Line Interface

```bash
# Play-by-play
scrapernhl ahl   game 1027781              --output game.csv
scrapernhl game  2023020001               --output nhl_game.json

# Player stats (non-NHL)
scrapernhl ahl   stats --season 90 --player-type skater  --output stats.csv
scrapernhl ohl   stats --season 83 --player-type goalie  --output goalies.json

# NHL player stats (top-level command, requires team + season)
scrapernhl stats MTL 20252026            --output mtl_skaters.csv
scrapernhl stats MTL 20252026 --goalies  --output mtl_goalies.csv

# Schedule
scrapernhl whl   schedule --season 289   --output schedule.csv
scrapernhl schedule MTL 20252026         --output nhl_schedule.csv

# Standings
scrapernhl standings                     --output standings.csv
scrapernhl qmjhl standings --season 211  --output standings.json

scrapernhl --help
scrapernhl ahl --help
```

---

## Important Behavior Notes

**NHL league-wide data uses multiple requests.**
`nhl.schedule()` combines weekly schedules; `nhl.player_stats()` combines
team-specific statistics, so traded players may appear once per team. Pass a
team tricode such as `MTL` to request just one club.

When combining team schedule DataFrames yourself, use `pd.concat`, not
`pd.json_normalize`, and remove games that appear for both teams:

```python
teams = nhl.scrape_teams()["team_code"]
schedules = pd.concat([nhl.scrape_schedule(team) for team in teams], ignore_index=True)
schedules = schedules.drop_duplicates(subset="game_id").reset_index(drop=True)
```

For the full NHL schedule, prefer `nhl.schedule(team="all")`.

**Bootstrap data is lazy for non-NHL leagues.**
The first metadata access fetches teams, seasons, and configuration. By default a failed fetch logs a warning and returns empty metadata; use `HockeyScraper('ahl', strict=True)` to raise an `APIError` instead. On an NHL scraper, strict mode also raises for failed HTTP responses fetched by `goal_replay()` and the replay-analysis methods.

**Check batch completeness.** `scrape_multiple_games(..., return_errors=True)` returns data, errors, and missing game IDs. For bundle, historical dataset, and training dataset calls, pass `strict=True` to raise `BatchScrapeError` with failed game IDs instead of accepting partial results. `historical_pbp_analytics(..., strict=True)` offers the same protection. Async bundle collection fails on errors and limits concurrency to four games by default; pass `concurrency=` to change it.

**Legacy xG prediction is deprecated, but remains available.** Install `scrapernhl[analytics]` to use the bundled model; its predictions should not be treated as a validated current model.

**Caching is automatic and disk-based.**
Valid older JSON entries are migrated on access without resetting their
expiration; malformed entries or filesystem errors still produce warnings.

| Data type | Cache TTL |
|-----------|-----------|
| Play-by-play | None (always fresh) |
| Schedule | 1 hour |
| Player stats | 1 hour |
| Standings | 30 minutes |
| Roster | 24 hours |

---

## Running Tests

```bash
# Integration tests — require a network connection
pytest -m integration tests/test_client.py -v

# Run only a specific class
pytest -m integration tests/test_client.py::TestNHLAnalytics -v
pytest -m integration tests/test_client.py::TestPlayByPlay -v
```

The default test run excludes live integration tests. CI also runs a small scheduled live smoke test; the full live suite remains a separate release check.

---

## Project Structure

```text
scrapernhl/
├── __init__.py         # Public API: HockeyScraper, scrape()
├── client.py           # Public HockeyScraper facade
├── client_dataset.py   # Dataset / bundle orchestration helpers
├── client_replay.py    # Replay-specific client helpers
├── config.py           # League configs, API keys, cache TTLs
├── schema.py           # Formal table, feature, target, and manifest contracts
├── dataset.py          # Bundle artifacts, parquet I/O, manifests
├── features.py         # Feature / target registry and ML dataset builders
├── urls.py             # URL builders for every league/endpoint
├── parsers.py          # Extract records from raw API responses
├── transform.py        # Normalize coordinates, events, times
├── enrichment.py       # Add team names, season metadata (non-NHL)
├── utils.py            # Rate limiter, disk cache, HTTP session
├── cli.py              # Click-based CLI
└── nhl/
    ├── scraper_legacy.py   # Backward-compatible NHL import shim
    ├── compat.py           # Legacy compatibility wrappers
    ├── legacy_engine       # Import alias preserved via nhl.__init__
    ├── html_pbp.py         # NHL HTML play-by-play report fetch/parse helpers
    ├── html_shifts.py      # NHL HTML shifts report fetch/parse helpers
    ├── html_rosters.py     # NHL roster-report, officials, and game-info parsers
    ├── utils.py            # NHL utility constants and compatibility helpers
    ├── legacy_metrics.py   # Extracted matrix/combo/xG analytics block
    ├── replay.py           # Replay context and tracking helpers
    ├── analytics.py        # Advanced analytics (Corsi, scoring chances, zone starts)
    └── scrapers/           # Modular per-endpoint scrapers
```

---

## Contributing

Bug reports and pull requests are welcome at <https://github.com/maxtixador/scrapernhl>.

## License

MIT

## Author

**Max Tixador**
[@woumaxx](https://x.com/woumaxx) · [@HabsBrain.com](https://bsky.app/profile/habsbrain.com) · [maxtixador@gmail.com](mailto:maxtixador@gmail.com)
