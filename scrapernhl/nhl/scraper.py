"""
NHL Scraper — bridge module (re-export layer).

**Purpose:** This module exists solely to re-export public symbols from
``nhl/scrapers/*`` into the ``scrapernhl.nhl`` package namespace. It is not a
canonical implementation home; nothing should be *defined* here.

``nhl/__init__.py`` previously did ``from .scraper import *`` to pull all
scraper symbols into the package root. That star-import has been replaced with
an explicit ``__all__``-gated import in ``nhl/__init__.py`` (0.4.0). This file
is retained as the single source of truth for what the bridge exposes so that
the ``__init__.py`` ``__all__`` can be maintained in one place.

**Layer table row:**

| Layer               | File              | Responsibility                          |
|---------------------|-------------------|-----------------------------------------|
| NHL scraper bridge  | ``nhl/scraper.py``| Re-exports ``scrapers/*`` symbols into  |
|                     |                   | ``nhl/__init__``; not a canonical       |
|                     |                   | module — exists only to satisfy the     |
|                     |                   | explicit import in ``nhl/__init__.py``. |

For new code, import directly from the relevant sub-module, e.g.::

    from scrapernhl.nhl.scrapers.teams import scrapeTeams
    from scrapernhl.nhl.analytics import calculate_corsi
"""

# Re-export scraper functions for backward compatibility
# Legacy default constants (kept for backward compatibility)
DEFAULT_TEAM = "MTL"
DEFAULT_SEASON = "20252026"
DEFAULT_DATE = "2025-11-11"

# Re-export HTTP and utility functions
from scrapernhl.core.http import DEFAULT_HEADERS, DEFAULT_TIMEOUT, fetch_json_async  # noqa: E402
from scrapernhl.nhl.utils import (
    EVENT_MAPPING,
    _add_normalized_coordinates,
    _dedup_cols,
    _group_merge_index,
    fetch_html,
    fetch_html_async,
    fetch_json,
    json_normalize,
    time_str_to_seconds,
)
from scrapernhl.nhl.scrapers.draft import (
    getDraftData,
    getRecordsDraftData,
    getRecordsTeamDraftHistoryData,
    scrapeDraftData,
    scrapeDraftRecords,
    scrapeTeamDraftHistory,
)
from scrapernhl.nhl.scrapers.games import (
    convert_json_to_goal_url,
    getGameData,
    getGoalReplayData,
    scrapePlays,
)
from scrapernhl.nhl.scrapers.roster import getRosterData, scrapeRoster
from scrapernhl.nhl.scrapers.schedule import getScheduleData, scrapeSchedule
from scrapernhl.nhl.scrapers.standings import getStandingsData, scrapeStandings
from scrapernhl.nhl.scrapers.stats import getTeamStatsData, scrapeTeamStats
from scrapernhl.nhl.scrapers.teams import getTeamsData, scrapeTeams


# Legacy functions - imported lazily to avoid heavy dependencies
# These will be gradually migrated to proper modules
def __getattr__(name):
    """Lazy import of legacy functions to avoid loading heavy dependencies."""
    legacy_functions = {
        'scrapeHtmlPbp', 'scrapeHtmlPbp_async', 'scrapeHTMLShifts', 'scrapeHTMLShifts_async',
        'scrape_html_pbp', 'scrape_shifts', 'scrape_shifts_async', 'scrape_game', 'scrape_game_async',
        'parse_html_pbp', 'parse_html_shifts', 'parse_html_rosters',
        'build_shifts_events', 'add_strengths_to_shifts_events', 'build_strength_segments_from_shifts',
        'strengths_by_second_from_segments', 'build_on_ice_long', 'build_on_ice_wide',
        'seconds_matrix', 'strengths_by_second', 'toi_by_strength_all',
        'shared_toi_teammates_by_strength', 'shared_toi_opponents_by_strength',
        'combos_teammates_by_strength', 'combos_opponents_by_strength', 'combo_toi_by_strength',
        'combo_shot_metrics_by_strength', 'toi_by_strength', 'toi_by_player_and_strength',
        'toi_by_player_and_score_state',
        'on_ice_stats_by_player_strength', 'combo_on_ice_stats', 'combo_on_ice_stats_both_teams',
        'team_strength_aggregates', '_add_normalized_coordinates', 'EVENT_MAPPING',
    }

    if name in legacy_functions:
        from scrapernhl.nhl import scraper_legacy
        return getattr(scraper_legacy, name)

    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")

__all__ = [
    # Teams
    "getTeamsData",
    "scrapeTeams",
    # Schedule
    "getScheduleData",
    "scrapeSchedule",
    # Standings
    "getStandingsData",
    "scrapeStandings",
    # Roster
    "getRosterData",
    "scrapeRoster",
    # Stats
    "getTeamStatsData",
    "scrapeTeamStats",
    # Draft
    "getDraftData",
    "scrapeDraftData",
    "getRecordsDraftData",
    "scrapeDraftRecords",
    "getRecordsTeamDraftHistoryData",
    "scrapeTeamDraftHistory",
    # Games
    "getGameData",
    "scrapePlays",
    "getGoalReplayData",
    "convert_json_to_goal_url",
    # HTTP & Utils
    "fetch_json",
    "fetch_html",
    "fetch_html_async",
    "fetch_json_async",
    "time_str_to_seconds",
    "json_normalize",
    "_dedup_cols",
    "_group_merge_index",
    # Config
    "DEFAULT_HEADERS",
    "DEFAULT_TIMEOUT",
    "DEFAULT_TEAM",
    "DEFAULT_SEASON",
    "DEFAULT_DATE",
    # Legacy/Advanced functions (lazy-loaded)
    "scrapeHtmlPbp",
    "scrapeHtmlPbp_async",
    "scrapeHTMLShifts",
    "scrapeHTMLShifts_async",
    "scrape_html_pbp",
    "scrape_shifts",
    "scrape_shifts_async",
    "scrape_game",
    "scrape_game_async",
    "parse_html_pbp",
    "parse_html_shifts",
    "parse_html_rosters",
    "build_shifts_events",
    "add_strengths_to_shifts_events",
    "build_strength_segments_from_shifts",
    "strengths_by_second_from_segments",
    "build_on_ice_long",
    "build_on_ice_wide",
    "seconds_matrix",
    "strengths_by_second",
    "toi_by_strength_all",
    "shared_toi_teammates_by_strength",
    "shared_toi_opponents_by_strength",
    "combos_teammates_by_strength",
    "combos_opponents_by_strength",
    "combo_toi_by_strength",
    "combo_shot_metrics_by_strength",
    "toi_by_strength",
    "toi_by_player_and_strength",
    "toi_by_player_and_score_state",
    "on_ice_stats_by_player_strength",
    "combo_on_ice_stats",
    "combo_on_ice_stats_both_teams",
    "team_strength_aggregates",
    "_add_normalized_coordinates",
    "EVENT_MAPPING",
]
