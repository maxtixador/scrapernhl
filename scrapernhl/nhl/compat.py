"""Backward-compatible NHL wrapper surface.

This module preserves the historical function-level import surface that was
previously implemented in ``legacy_engine.py``. New code should prefer the
canonical modules (`scrapers/*`, `game_pipeline.py`, `html_*`, `utils.py`,
`legacy_metrics.py`) directly.

.. deprecated:: 0.4.0
    All public names from this module are deprecated. Import from the
    canonical sub-modules instead (see each function's docstring for the
    replacement). This module will be removed in a future release.
"""

# ruff: noqa: E402,F401,N802,N803

import warnings
from typing import Any

import pandas as pd
import polars as pl

from scrapernhl.core.logging_config import get_logger
from scrapernhl.nhl.html_pbp import parse_html_pbp, scrapeHtmlPbp, scrapeHtmlPbp_async  # noqa: F401
from scrapernhl.nhl.html_rosters import (  # noqa: F401
    _parse_game_info,
    _parse_officials,
    _parse_team_roster,
    parse_html_rosters,
)
from scrapernhl.nhl.html_shifts import (  # noqa: F401
    parse_html_shifts,
    scrapeHTMLShifts,
    scrapeHTMLShifts_async,
)
from scrapernhl.nhl.on_ice import build_on_ice_long, build_on_ice_wide  # noqa: F401
from scrapernhl.nhl.on_ice import ensure_list as _ensure_list  # noqa: F401
from scrapernhl.nhl.scrapers import draft as draft_scrapers
from scrapernhl.nhl.scrapers import games as game_scrapers
from scrapernhl.nhl.scrapers import roster as roster_scrapers
from scrapernhl.nhl.scrapers import schedule as schedule_scrapers
from scrapernhl.nhl.scrapers import standings as standings_scrapers
from scrapernhl.nhl.scrapers import stats as stats_scrapers
from scrapernhl.nhl.scrapers import teams as team_scrapers
from scrapernhl.nhl.scrapers.games import convert_json_to_goal_url, getGoalReplayData  # noqa: F401
from scrapernhl.nhl.shift_events import (  # noqa: F401
    add_strengths_to_shifts_events,
    build_shifts_events,
    build_strength_segments_from_shifts,
    strengths_by_second_from_segments,
)
from scrapernhl.nhl.stages import (  # noqa: F401
    align_html_and_api_pbp,
    apply_on_ice_mappings,
    apply_player_assignments,
    apply_strength_and_zone_stages,
    expand_on_ice_player_columns,
    finalize_game_data,
)
from scrapernhl.nhl.utils import (  # noqa: F401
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
from scrapernhl.urls import (  # noqa: F401
    build_nhl_franchise_url,
    build_nhl_goal_replay_url,
    build_nhl_records_draft_url,
    build_nhl_records_franchise_url,
    build_nhl_records_team_draft_history_url,
    build_nhl_schedule_calendar_url,
    build_nhl_schedule_url,
)

# Logging setup with new infrastructure
LOG = get_logger(__name__)


# Scrape NHL Teams
def getTeamsData(source: str = "calendar") -> list[dict]:
    """Backward-compatible wrapper over the canonical teams scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.teams.getTeamsData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getTeamsData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.teams.getTeamsData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return team_scrapers.getTeamsData(source=source)

def scrapeTeams(source: str = "calendar", output_format: str = "pandas") -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical teams scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.teams.scrapeTeams` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeTeams is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.teams.scrapeTeams instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return team_scrapers.scrapeTeams(source=source, output_format=output_format)

# Scrape NHL Schedule
def getScheduleData(team: str = "MTL", season: str | int = "20252026") -> list[dict]:
    """Backward-compatible wrapper over the canonical schedule scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.schedule.getScheduleData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getScheduleData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.schedule.getScheduleData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return schedule_scrapers.getScheduleData(team=team, season=season)

def scrapeSchedule(team: str = "MTL", season: str | int = "20252026", output_format: str = "pandas") -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical schedule scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.schedule.scrapeSchedule` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeSchedule is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.schedule.scrapeSchedule instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return schedule_scrapers.scrapeSchedule(team=team, season=season, output_format=output_format)

# Scrape NHL Standings
def getStandingsData(date: str | None = None, use_rich: bool | None = None) -> list[dict]:
    """Backward-compatible wrapper over the canonical standings scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.standings.getStandingsData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getStandingsData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.standings.getStandingsData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    if date is None:
        return standings_scrapers.getStandingsData(use_rich=use_rich)
    return standings_scrapers.getStandingsData(date=date, use_rich=use_rich)

def scrapeStandings(
    date: str | None = None,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical standings scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.standings.scrapeStandings` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeStandings is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.standings.scrapeStandings instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    if date is None:
        return standings_scrapers.scrapeStandings(
            output_format=output_format,
            use_rich=use_rich,
        )
    return standings_scrapers.scrapeStandings(
        date=date,
        output_format=output_format,
        use_rich=use_rich,
    )

# Scrape NHL Roster
def getRosterData(team: str = "MTL", season: str | int = "20242025") -> list[dict]:
    """Backward-compatible wrapper over the canonical roster scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.roster.getRosterData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getRosterData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.roster.getRosterData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return roster_scrapers.getRosterData(team=team, season=season)

def scrapeRoster(team: str = "MTL", season: str | int = "20242025", output_format: str = "pandas") -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical roster scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.roster.scrapeRoster` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeRoster is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.roster.scrapeRoster instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return roster_scrapers.scrapeRoster(team=team, season=season, output_format=output_format)


# Scrape Team Stats
def getTeamStatsData(
    team: str = "MTL",
    season: str | int = "20252026",
    session: str | int = 2,
    goalies: bool = False,
    use_rich: bool | None = None,
) -> list[dict]:
    """Backward-compatible wrapper over the canonical team stats scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.stats.getTeamStatsData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getTeamStatsData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.stats.getTeamStatsData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return stats_scrapers.getTeamStatsData(
        team=team,
        season=season,
        session=session,
        goalies=goalies,
        use_rich=use_rich,
    )

def scrapeTeamStats(
    team: str = "MTL",
    season: str | int = "20252026",
    session: str | int = 2,
    goalies: bool = False,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical team stats scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.stats.scrapeTeamStats` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeTeamStats is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.stats.scrapeTeamStats instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return stats_scrapers.scrapeTeamStats(
        team=team,
        season=season,
        session=session,
        goalies=goalies,
        output_format=output_format,
        use_rich=use_rich,
    )


# Scrape NHL Draft Data
def getDraftData(
    year: str | int = "2024",
    round: str | int = "all",
    use_rich: bool | None = None,
) -> list[dict]:
    """Backward-compatible wrapper over the canonical draft scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.getDraftData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getDraftData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.getDraftData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.getDraftData(year=year, round=round, use_rich=use_rich)

def scrapeDraftData(
    year: str | int = "2024",
    round: str | int = "all",
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical draft scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.scrapeDraftData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeDraftData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.scrapeDraftData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.scrapeDraftData(
        year=year,
        round=round,
        output_format=output_format,
        use_rich=use_rich,
    )


# Scrape NHL Draft Records
def getRecordsDraftData(year: str | int = "2025", use_rich: bool | None = None) -> list[dict]:
    """Backward-compatible wrapper over the canonical draft records scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.getRecordsDraftData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getRecordsDraftData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.getRecordsDraftData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.getRecordsDraftData(year=year, use_rich=use_rich)

def scrapeDraftRecords(
    year: str | int = "2025",
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical draft records scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.scrapeDraftRecords` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeDraftRecords is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.scrapeDraftRecords instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.scrapeDraftRecords(
        year=year,
        output_format=output_format,
        use_rich=use_rich,
    )


# Scrape NHL Team Draft History
def getRecordsTeamDraftHistoryData(
    franchise: str | int = 1,
    use_rich: bool | None = None,
) -> list[dict]:
    """Backward-compatible wrapper over the canonical team draft-history scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.getRecordsTeamDraftHistoryData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getRecordsTeamDraftHistoryData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.getRecordsTeamDraftHistoryData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.getRecordsTeamDraftHistoryData(
        franchise=franchise,
        use_rich=use_rich,
    )

def scrapeTeamDraftHistory(
    franchise: str | int = 1,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical team draft-history scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.scrapeTeamDraftHistory` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeTeamDraftHistory is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.scrapeTeamDraftHistory instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.scrapeTeamDraftHistory(
        franchise=franchise,
        output_format=output_format,
        use_rich=use_rich,
    )


def getCentralScoutingRankingsData(
    year: str | int,
    *,
    category: int | str = 1,
    use_rich: bool | None = None,
) -> list[dict[str, Any]]:
    """Backward-compatible wrapper over the canonical Central Scouting scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.getCentralScoutingRankingsData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getCentralScoutingRankingsData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.getCentralScoutingRankingsData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.getCentralScoutingRankingsData(
        year=year,
        category=category,
        use_rich=use_rich,
    )


def scrapeCentralScoutingRankings(
    year: str | int,
    *,
    category: int | str = 1,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical Central Scouting scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.draft.scrapeCentralScoutingRankings` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapeCentralScoutingRankings is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.draft.scrapeCentralScoutingRankings instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return draft_scrapers.scrapeCentralScoutingRankings(
        year=year,
        category=category,
        output_format=output_format,
        use_rich=use_rich,
    )


def getGameData(
    game: str | int,
    addGoalReplayData: bool = False,
    use_rich: bool | None = None,
) -> dict:
    """Backward-compatible wrapper over the canonical game-data scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.games.getGameData` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.getGameData is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.games.getGameData instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return game_scrapers.getGameData(
        game=game,
        addGoalReplayData=addGoalReplayData,
        use_rich=use_rich,
    )

def scrapePlays(
    game: str | int,
    addGoalReplayData: bool = False,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Backward-compatible wrapper over the canonical play-by-play scraper.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.scrapers.games.scrapePlays` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrapePlays is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.scrapers.games.scrapePlays instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return game_scrapers.scrapePlays(
        game=game,
        addGoalReplayData=addGoalReplayData,
        output_format=output_format,
        use_rich=use_rich,
    )


from .game_pipeline import (  # noqa: E402,F401
    _build_game_dataframe,
    _build_shifts_dataframe,
    _build_sweater_number_lookup,
    _fetch_parsed_shifts_report,
    _fetch_parsed_shifts_report_async,
    _fetch_scrape_game_sources,
    _fetch_scrape_game_sources_async,
    _map_numbers,
    _map_numbers_with_lookup,
    _split_time_range,
    scrape_html_pbp,
    scrape_html_pbp_async,
    scrape_shifts,
    scrape_shifts_async,
)
from .legacy_metrics import (  # noqa: E402,F401
    _align_to_training_columns,
    _build_empty_cols,
    _ensure_columns,
    _expand_mi_tuple,
    _mk_rows_df,
    _rect_to_long,
    _square_to_long,
    _stack_all_columns_to_series,
    build_shots_design_matrix,
    combo_on_ice_stats,
    combo_on_ice_stats_both_teams,
    combo_shot_metrics_by_strength,
    combo_toi_by_strength,
    combos_opponents_by_strength,
    combos_teammates_by_strength,
    engineer_xg_features,
    on_ice_stats_by_player_strength,
    pipeline,
    predict_xg_for_pbp,
    seconds_matrix,
    shared_toi_opponents_by_strength,
    shared_toi_teammates_by_strength,
    strengths_by_second,
    team_strength_aggregates,
    toi_by_player_and_score_state,
    toi_by_player_and_strength,
    toi_by_strength,
    toi_by_strength_all,
)


def scrape_game(
    game_id: int | str,
    addGoalReplayData: bool = False,  # noqa: N803
    include_tuple: bool = False,
) -> pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]:
    """Backward-compatible wrapper over the canonical NHL game pipeline.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.game_pipeline.scrape_game` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrape_game is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.game_pipeline.scrape_game instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from .game_pipeline import scrape_game as canonical_scrape_game

    return canonical_scrape_game(
        game_id,
        add_goal_replay_data=addGoalReplayData,
        include_tuple=include_tuple,
    )


async def scrape_game_async(
    game_id: int | str,
    addGoalReplayData: bool = False,  # noqa: N803
    include_rosters: bool = False,
    include_shifts: bool = False,
    include_seconds_matrix: bool = False,
    include_strengths: bool = False,
) -> pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]:
    """Backward-compatible async wrapper over the canonical NHL game pipeline.

    .. deprecated:: 0.4.0
        Use :func:`scrapernhl.nhl.game_pipeline.scrape_game_async` instead.
    """
    warnings.warn(
        "scrapernhl.nhl.compat.scrape_game_async is deprecated and will be removed in a future release. "
        "Use scrapernhl.nhl.game_pipeline.scrape_game_async instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from .game_pipeline import scrape_game_async as canonical_scrape_game_async

    return await canonical_scrape_game_async(
        game_id,
        add_goal_replay_data=addGoalReplayData,
        include_rosters=include_rosters,
        include_shifts=include_shifts,
        include_seconds_matrix=include_seconds_matrix,
        include_strengths=include_strengths,
    )
