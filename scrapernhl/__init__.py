"""ScraperNHL - Unified hockey data scraper."""

from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version
from typing import Any

try:
    __version__ = version("scrapernhl")
except PackageNotFoundError:
    __version__ = "unknown"

from .client import HockeyScraper
from .config import LeagueType
from .core.http import fetch_raw
from .dataset import GameBundle, benchmark_historical_engines, build_historical_table
from .features import (
    HistoricalPBPAnalyticsTables,
    PBPAnalyticsTables,
    TrainingDataset,
    benchmark_feature_engines,
    build_event_feature_frame,
    build_historical_feature_frame,
    build_historical_nhl_pbp_analytics_tables,
    build_nhl_pbp_analytics_tables,
    build_replay_feature_frame,
    build_score_state_feature_frame,
    build_training_dataset,
    list_feature_sets,
    list_targets,
)
from .schema import DatasetManifest, FeatureSetSpec, TableSchema, TargetSpec
from .transform import join_tracking_with_pbp, summarize_tracking_df, tracking_dict_to_df

__all__ = [
    'scrape',
    'HockeyScraper',
    'GameBundle',
    'HistoricalPBPAnalyticsTables',
    'PBPAnalyticsTables',
    'TrainingDataset',
    'DatasetManifest',
    'FeatureSetSpec',
    'TableSchema',
    'TargetSpec',
    'benchmark_feature_engines',
    'benchmark_historical_engines',
    'build_event_feature_frame',
    'build_historical_feature_frame',
    'build_historical_nhl_pbp_analytics_tables',
    'build_nhl_pbp_analytics_tables',
    'build_historical_table',
    'build_replay_feature_frame',
    'build_score_state_feature_frame',
    'build_training_dataset',
    'fetch_raw',
    'list_feature_sets',
    'list_targets',
    'tracking_dict_to_df',
    'join_tracking_with_pbp',
    'summarize_tracking_df',
]


# Functional API (DeepSeek style)
def scrape(league: LeagueType, data_type: str = 'pbp', **kwargs: Any) -> Any:
    """
    Simple functional interface.

    Examples:
        >>> scrape('qmjhl', 'pbp', game_id=31171)
        >>> scrape('ahl', 'stats', season=90, position='skaters')
        >>> scrape('ohl', 'teams', season=83)
        >>> scrape('nhl', 'teams_by_season', season=20242025)
        >>> scrape('pwhl', 'seasons')
    """
    scraper = HockeyScraper(league)

    methods: dict[str, Callable[..., Any]] = {
        'pbp': scraper.play_by_play,
        'stats': scraper.player_stats,
        'schedule': scraper.schedule,
        'roster': scraper.roster,
        'standings': scraper.standings,
        'teams_by_season': scraper.teams_by_season,
        'scrape_teams': scraper.scrape_teams,
        'seasons': scraper.seasons,
        'raw_source': scraper.raw_source,
    }

    if league.lower() == 'nhl':
        methods['teams'] = scraper.scrape_teams
    else:
        methods['teams'] = scraper.teams_by_season

    if data_type not in methods:
        raise ValueError(f"Invalid data_type: {data_type}")

    return methods[data_type](**kwargs)
