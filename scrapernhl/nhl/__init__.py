"""NHL-specific scraping functionality."""

import sys

from . import compat as legacy_engine

# Import main scraper functions
# Import NHL analytics
from .analytics import (
    analyze_shooting_patterns,
    calculate_corsi,
    calculate_fenwick,
    calculate_player_stats_summary,
    calculate_player_toi,
    calculate_score_effects,
    calculate_shot_angle,
    calculate_shot_distance,
    calculate_team_stats_summary,
    calculate_zone_start_percentage,
    create_analytics_report,
    identify_scoring_chances,
)

# Explicit imports from scrapers/* — replaces the previous ``from .scraper import *``.
# Only public, non-internal symbols are listed here. Internal helpers (prefixed
# with ``_``) and lazy-loaded legacy names are intentionally excluded from this
# namespace; callers that need them should import from the canonical sub-module.
from .scraper import (
    DEFAULT_DATE,
    # Config constants
    DEFAULT_HEADERS,
    DEFAULT_SEASON,
    DEFAULT_TEAM,
    DEFAULT_TIMEOUT,
    convert_json_to_goal_url,
    fetch_html,
    fetch_html_async,
    # HTTP & Utils
    fetch_json,
    fetch_json_async,
    # Draft
    getDraftData,
    # Games
    getGameData,
    getGoalReplayData,
    getRecordsDraftData,
    getRecordsTeamDraftHistoryData,
    # Roster
    getRosterData,
    # Schedule
    getScheduleData,
    # Standings
    getStandingsData,
    # Teams
    getTeamsData,
    # Stats
    getTeamStatsData,
    json_normalize,
    scrapeDraftData,
    scrapeDraftRecords,
    scrapePlays,
    scrapeRoster,
    scrapeSchedule,
    scrapeStandings,
    scrapeTeamDraftHistory,
    scrapeTeams,
    scrapeTeamStats,
    time_str_to_seconds,
)

# Import NHL-specific scrapers
from .scrapers.players import (
    scrapeMultiplePlayerStats,
    scrapePlayerGameLog,
    scrapePlayerProfile,
    scrapePlayerSeasonStats,
    scrapeTeamPlayerStats,
    scrapeTeamRoster,
)

__all__ = [
    # Player Scrapers
    'scrapePlayerProfile',
    'scrapePlayerSeasonStats',
    'scrapePlayerGameLog',
    'scrapeMultiplePlayerStats',
    'scrapeTeamRoster',
    'scrapeTeamPlayerStats',
    # Analytics
    'calculate_shot_distance',
    'calculate_shot_angle',
    'identify_scoring_chances',
    'calculate_corsi',
    'calculate_fenwick',
    'calculate_player_toi',
    'calculate_zone_start_percentage',
    'calculate_team_stats_summary',
    'calculate_player_stats_summary',
    'calculate_score_effects',
    'analyze_shooting_patterns',
    'create_analytics_report',
    # Teams
    'getTeamsData',
    'scrapeTeams',
    # Schedule
    'getScheduleData',
    'scrapeSchedule',
    # Standings
    'getStandingsData',
    'scrapeStandings',
    # Roster
    'getRosterData',
    'scrapeRoster',
    # Stats
    'getTeamStatsData',
    'scrapeTeamStats',
    # Draft
    'getDraftData',
    'scrapeDraftData',
    'getRecordsDraftData',
    'scrapeDraftRecords',
    'getRecordsTeamDraftHistoryData',
    'scrapeTeamDraftHistory',
    # Games
    'getGameData',
    'scrapePlays',
    'getGoalReplayData',
    'convert_json_to_goal_url',
    # HTTP & Utils
    'fetch_json',
    'fetch_html',
    'fetch_html_async',
    'fetch_json_async',
    'time_str_to_seconds',
    'json_normalize',
    # Config constants
    'DEFAULT_HEADERS',
    'DEFAULT_TIMEOUT',
    'DEFAULT_TEAM',
    'DEFAULT_SEASON',
    'DEFAULT_DATE',
]

# Preserve ``scrapernhl.nhl.legacy_engine`` as an import alias after removing
# the old module file. Older code and tests still import that path directly.
sys.modules.setdefault(__name__ + ".legacy_engine", legacy_engine)
