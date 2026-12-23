# scrapernhl/urls.py
"""URL builders for every league / endpoint combination."""

from typing import Any
from urllib.parse import urlencode

from .config import LeagueConfig


def _query(params: dict[str, Any]) -> str:
    """Return an encoded query string, excluding None values."""
    clean = {key: value for key, value in params.items() if value is not None}
    return urlencode(clean, doseq=True)


def _with_query(base_url: str, params: dict[str, Any]) -> str:
    return f"{base_url}?{_query(params)}"


def build_bootstrap_url(
    config: LeagueConfig,
    game_id: int | None,
    season: str,
    page_name: str,
    **filters: Any,
) -> str:
    params = {
        "feed": "statviewfeed",
        "view": "bootstrap",
        "season": season,
        "pageName": page_name,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        "site_id": config.site_id,
        "game_id": game_id,
        **filters,
    }
    return _with_query(config.base_url, params)


def build_pbp_url(league: str, config: LeagueConfig, game_id: int) -> str:
    if league == "nhl":
        return f"{config.base_url}/v1/gamecenter/{game_id}/play-by-play"

    params: dict[str, Any] = {
        "feed": "statviewfeed" if config.pbp_style == "hockeytech_a" else "gc",
        "game_id": game_id,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        "fmt": "json",
        "lang": "en",
    }
    if config.pbp_style == "hockeytech_a":
        params["view"] = "gameCenterPlayByPlay"
    else:
        params["tab"] = "pxpverbose"

    return _with_query(config.base_url, params)


def build_stats_url(
    league: str,
    config: LeagueConfig,
    season: int,
    team: str,
    position: str,
    **filters: Any,
) -> str:
    if league == "nhl":
        if str(team).strip().lower() == "all":
            raise ValueError("NHL league-wide stats require multiple URLs; use player_stats() instead")
        if position not in ("skaters", "goalies"):
            raise ValueError("NHL position must be 'skaters' or 'goalies'")
        session = filters.pop("session", 2)
        if filters:
            raise ValueError(f"Unsupported NHL stats filters: {', '.join(sorted(filters))}")
        return f"{config.base_url}/v1/club-stats/{team}/{season}/{session}"

    view = "players"
    if position == "goalies":
        filters["position"] = "goalies"

    # HockeyTech APIs default to 20 results; request all players.
    filters.setdefault("start", 0)
    filters.setdefault("limit", 2000)

    params = {
        "feed": "statviewfeed",
        "view": view,
        "season": season,
        "team": team,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        "site_id": config.site_id,
        **filters,
    }
    return _with_query(config.base_url, params)


def build_schedule_url(
    league: str,
    config: LeagueConfig,
    team: str,
    season: int,
    **filters: Any,
) -> str:
    if league == "nhl":
        if str(team).strip().lower() == "all":
            raise ValueError("NHL league-wide schedules require multiple URLs; use schedule() instead")
        if filters:
            raise ValueError(f"Unsupported NHL schedule filters: {', '.join(sorted(filters))}")
        return f"{config.base_url}/v1/club-schedule-season/{team}/{season}"

    params = {
        "feed": "statviewfeed",
        "view": "schedule",
        "season": season,
        "team": team,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        **filters,
    }
    return _with_query(config.base_url, params)


def build_roster_url(league: str, config: LeagueConfig, team: str, season: int) -> str:
    if league == "nhl":
        return f"{config.base_url}/v1/roster/{team}/{season}"

    params = {
        "feed": "statviewfeed",
        "view": "roster",
        "team_id": team,
        "season_id": season,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
    }
    return _with_query(config.base_url, params)


_NHL_BASE = "https://api-web.nhle.com"


def build_nhl_pbp_url(game_id: int | str) -> str:
    """NHL: play-by-play for a game."""
    return f"{_NHL_BASE}/v1/gamecenter/{game_id}/play-by-play"


def build_nhl_schedule_url(team: str, season: int | str) -> str:
    """NHL: full season schedule for a team."""
    return f"{_NHL_BASE}/v1/club-schedule-season/{team}/{season}"


def build_nhl_standings_url(date: str) -> str:
    """NHL: standings for a specific date (YYYY-MM-DD)."""
    return f"{_NHL_BASE}/v1/standings/{date}"


def build_nhl_roster_url(team: str, season: int | str) -> str:
    """NHL: roster for a team and season."""
    return f"{_NHL_BASE}/v1/roster/{team}/{season}"


def build_nhl_club_stats_url(team: str, season: int | str, session: int | str = 2) -> str:
    """NHL: skater/goalie stats for a team, season, and session."""
    return f"{_NHL_BASE}/v1/club-stats/{team}/{season}/{session}"


def build_teams_by_season_url(config: LeagueConfig, season: int, *, as_of: str | None = None) -> str:
    """NHL: standings endpoint used to derive the team list for a given season."""
    year = int(str(season)[:4])
    date = as_of or f"{year + 1}-01-01"
    return f"{config.base_url}/v1/standings/{date}"


def build_nhl_seasons_url() -> str:
    """NHL: full seasons list from the stats REST API."""
    return "https://api.nhle.com/stats/rest/en/season"


# ---------------------------------------------------------------------------
# NHL-only endpoints (used by scraper_legacy / analytics layer)
# ---------------------------------------------------------------------------

def build_nhl_schedule_calendar_url() -> str:
    """NHL: current schedule calendar (used to resolve active teams)."""
    return "https://api-web.nhle.com/v1/schedule-calendar/now"


def build_nhl_franchise_url() -> str:
    """NHL stats REST API: franchise list with first/last season."""
    return _with_query(
        "https://api.nhle.com/stats/rest/en/franchise",
        {"sort": "fullName", "include": ["lastSeason.id", "firstSeason.id"]},
    )


def build_nhl_records_franchise_url() -> str:
    """NHL records API: franchise list with full team details and logos."""
    return _with_query(
        "https://records.nhl.com/site/api/franchise",
        {
            "include": [
                "teams.id",
                "teams.active",
                "teams.triCode",
                "teams.placeName",
                "teams.commonName",
                "teams.fullName",
                "teams.logos",
                "teams.conference.name",
                "teams.division.name",
                "teams.franchiseTeam.firstSeason.id",
                "teams.franchiseTeam.lastSeason.id",
            ],
        },
    )


def build_nhl_draft_picks_url(year: int | str, round: int | str) -> str:  # noqa: A002
    """NHL: draft picks for a specific year and round."""
    return f"https://api-web.nhle.com/v1/draft/picks/{year}/{round}"


def build_nhl_records_draft_url(year: int) -> str:
    """NHL records API: all draft picks for a given year."""
    return _with_query(
        "https://records.nhl.com/site/api/draft",
        {
            "include": [
                "draftProspect.id",
                "player.birthStateProvince",
                "player.birthCountry",
                "player.position",
                "player.onRoster",
                "player.yearsPro",
                "player.firstName",
                "player.lastName",
                "player.id",
                "team.id",
                "team.placeName",
                "team.commonName",
                "team.fullName",
                "team.triCode",
                "team.logos",
                "franchiseTeam.franchise.mostRecentTeamId",
                "franchiseTeam.franchise.teamCommonName",
                "franchiseTeam.franchise.teamPlaceName",
            ],
            "cayenneExp": f" draftYear = {year}",
            "start": 0,
            "limit": 500,
        },
    )


def build_nhl_records_team_draft_history_url(franchise: int | str) -> str:
    """NHL records API: full draft history for a specific franchise."""
    return _with_query(
        "https://records.nhl.com/site/api/draft",
        {
            "include": [
                "draftProspect.id",
                "franchiseTeam",
                "player.birthStateProvince",
                "player.birthCountry",
                "player.position",
                "player.onRoster",
                "player.yearsPro",
                "player.firstName",
                "player.lastName",
                "player.id",
                "team.id",
                "team.placeName",
                "team.commonName",
                "team.fullName",
                "team.triCode",
                "team.logos",
            ],
            "cayenneExp": f'franchiseTeam.franchiseId="{franchise}"',
        },
    )


def build_nhl_draft_rankings_url(year: int | str, category: int | str) -> str:
    """NHL: Central Scouting draft rankings for one year/category pair."""
    return f"https://api-web.nhle.com/v1/draft/rankings/{year}/{category}"


def build_nhl_goal_replay_url(game_id: str, event_id: str) -> str:
    """NHL: PPT goal replay URL."""
    return f"https://www.nhl.com/ppt-replay/goal/{game_id}/{event_id}"


def build_nhl_player_landing_url(player_id: int) -> str:
    """NHL: player bio, position, current team, and career stats landing page."""
    return f"{_NHL_BASE}/v1/player/{player_id}/landing"


def build_nhl_player_game_log_url(player_id: int, season: int | str, game_type: int = 2) -> str:
    """NHL: per-game player stats for a given season.

    Parameters:
    - game_type: 2 = regular season, 3 = playoffs
    """
    return f"{_NHL_BASE}/v1/player/{player_id}/game-log/{season}/{game_type}"


def _nhl_html_report_parts(game_id: str) -> tuple[str, str, str]:
    """Return (first_year, second_year, short_id) derived from a game_id string."""
    first_year = game_id[:4]
    second_year = str(int(first_year) + 1)
    short_id = game_id[-6:].zfill(6)
    return first_year, second_year, short_id


def build_nhl_html_pbp_url(game_id: str) -> str:
    """NHL: HTML play-by-play report from nhl.com."""
    first_year, second_year, short_id = _nhl_html_report_parts(game_id)
    return f"https://www.nhl.com/scores/htmlreports/{first_year}{second_year}/PL{short_id}.HTM"


def build_nhl_html_shifts_home_url(game_id: str) -> str:
    """NHL: HTML home-team shift report from nhl.com."""
    first_year, second_year, short_id = _nhl_html_report_parts(game_id)
    return f"https://www.nhl.com/scores/htmlreports/{first_year}{second_year}/TH{short_id}.HTM"


def build_nhl_html_shifts_visitor_url(game_id: str) -> str:
    """NHL: HTML visiting-team shift report from nhl.com."""
    first_year, second_year, short_id = _nhl_html_report_parts(game_id)
    return f"https://www.nhl.com/scores/htmlreports/{first_year}{second_year}/TV{short_id}.HTM"


def build_player_page_url(config: LeagueConfig, player_id: int, season: int, stats_type: str = "standard") -> str:
    """HockeyTech: player profile page (bio, career stats, season stats, game log).

    Parameters:
    - player_id: HockeyTech player ID
    - season: Season ID (e.g. 90 for AHL)
    - stats_type: 'standard' (default) or 'bio' (bio only)
    """
    params = {
        "feed": "statviewfeed",
        "view": "player",
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        "player_id": player_id,
        "season_id": season,
        "site_id": config.site_id,
        "lang": "en",
        "statsType": stats_type,
    }
    return _with_query(config.base_url, params)


def build_standings_url(
    league: str,
    config: LeagueConfig,
    season: int | None,
    **filters: Any,
) -> str:
    if league == "nhl":
        if season is not None and not filters.get("date"):
            raise ValueError("NHL standings require an explicit date when season is supplied")
        date = filters.get("date", "now")
        return f"{config.base_url}/v1/standings/{date}"

    group_by = filters.pop("groupTeamsBy", "division")
    context = filters.pop("context", "overall")
    special = filters.pop("special", "false")

    params = {
        "feed": "statviewfeed",
        "view": "teams",
        "season": season,
        "key": config.api_key,
        "client_code": config.client_code,
        "league_id": config.league_id,
        "site_id": config.site_id,
        "groupTeamsBy": group_by,
        "context": context,
        "special": special,
        **filters,
    }
    return _with_query(config.base_url, params)
