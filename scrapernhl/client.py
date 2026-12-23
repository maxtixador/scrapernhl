# scrapernhl/client.py
"""Unified client for all hockey leagues."""

import asyncio
import json
import re
import warnings
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

import pandas as pd
import requests

from . import client_dataset, client_replay
from .config import CACHE_TTL, LEAGUES, LeagueType
from .core.logging_config import get_logger
from .dataset import GameBundle
from .enrichment import enrich_roster, enrich_schedule, enrich_standings, enrich_stats
from .exceptions import APIError, BatchScrapeError, RateLimitError
from .features import (
    HistoricalPBPAnalyticsTables,
    PBPAnalyticsTables,
    TrainingDataset,
    build_historical_nhl_pbp_analytics_tables,
    build_nhl_pbp_analytics_tables,
)
from .parsers import (
    parse_pbp,
    parse_player_page,
    parse_roster,
    parse_schedule,
    parse_standings,
    parse_stats,
)
from .schema import normalize_public_table, validate_public_table
from .transform import transform_pbp
from .urls import (
    build_bootstrap_url,
    build_nhl_club_stats_url,
    build_nhl_draft_picks_url,
    build_nhl_draft_rankings_url,
    build_nhl_franchise_url,
    build_nhl_html_pbp_url,
    build_nhl_html_shifts_home_url,
    build_nhl_html_shifts_visitor_url,
    build_nhl_player_game_log_url,
    build_nhl_player_landing_url,
    build_nhl_records_draft_url,
    build_nhl_records_franchise_url,
    build_nhl_records_team_draft_history_url,
    build_nhl_schedule_calendar_url,
    build_nhl_seasons_url,
    build_nhl_standings_url,
    build_pbp_url,
    build_player_page_url,
    build_roster_url,
    build_schedule_url,
    build_standings_url,
    build_stats_url,
    build_teams_by_season_url,
)
from .utils import Cache, RateLimiter, clean_jsonp, get_session, validate_game_id, validate_season

LOG = get_logger(__name__)

_RETRYABLE_BATCH_EXCEPTIONS = (APIError, RateLimitError)


@dataclass
class ScrapeResult:
    """Result envelope for batch scraping operations."""

    data: pd.DataFrame
    errors: list[tuple[int, Exception]] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)

    def __bool__(self) -> bool:
        return not self.data.empty or bool(self.errors) or bool(self.missing)


class HockeyScraper:
    """Unified scraper for all hockey leagues."""

    def __init__(self, league: LeagueType, *, strict: bool = False):
        """Create a scraper for the given league.

        Parameters:
        - league: One of 'nhl', 'ahl', 'pwhl', 'ohl', 'whl', 'qmjhl'

        Public attributes:
        - league (str): Normalised league code
        - config (LeagueConfig): League settings — api_key, league_id, site_id, base_url,
          pbp_style, canvas_size, rate limits. Useful when building custom HTTP requests.
        - bootstrap_data (dict | None): League metadata, fetched on first access (non-NHL only).
          Contains teams, seasons, divisions, conferences, and current scorebar.
        - strict: Raise on bootstrap and goal-replay HTTP failures rather than
          returning empty metadata. Batch strictness is controlled separately.
        """
        self.league = league.lower()
        self.strict = strict
        self.config = LEAGUES[self.league]
        self.session = get_session()
        self.cache = Cache()
        self.limiter = RateLimiter(
            calls=self.config.rate_limit_calls,
            period=self.config.rate_limit_period
        ) if self.league != 'nhl' else None

        # Bootstrap data is fetched lazily on first access (non-NHL only)
        self._bootstrap_data: dict | None = None
        # Lazily populated for QMJHL/WHL which don't expose playoff seasons in bootstrap
        self._extra_seasons: list[dict] | None = None
        # Team lookup dicts, built once from bootstrap on first access
        self._team_by_id: dict[str, dict] | None = None
        self._team_by_code: dict[str, dict] | None = None

    def _fetch_bootstrap_on_init(self) -> dict | None:
        """
        Fetch bootstrap data during initialization for non-NHL leagues.

        Returns:
            Bootstrap data dict, or None if fetch fails
        """
        try:
            url = build_bootstrap_url(
                self.config,
                game_id=None,
                season='latest',
                page_name='scorebar',
            )
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            text = clean_jsonp(response.text)
            return json.loads(text) if text else {}
        except Exception as e:
            if self.strict:
                raise APIError(f"Bootstrap fetch failed for {self.league}: {e}") from e
            LOG.warning(
                "Bootstrap fetch failed for %s league — metadata will be empty: %s",
                self.league, e,
            )
            return None

    # ========================================================================
    # Bootstrap Properties (convenience accessors)
    # ========================================================================

    @property
    def bootstrap_data(self) -> dict | None:
        """Full bootstrap response dict (lazy-fetched on first access for non-NHL leagues)."""
        if self._bootstrap_data is None and self.league != 'nhl':
            self._bootstrap_data = self._fetch_bootstrap_on_init()
        return self._bootstrap_data

    @bootstrap_data.setter
    def bootstrap_data(self, value: dict | None) -> None:
        self._bootstrap_data = value
        # Invalidate lookup dicts when bootstrap is refreshed
        self._team_by_id = None
        self._team_by_code = None

    @property
    def _bootstrap(self) -> dict:
        """Safe access to the current league's bootstrap subtree (lazy-fetched for non-NHL)."""
        data = self.bootstrap_data
        if not data:
            return {}
        return data.get(self.league, data)

    @property
    def teams(self) -> list:
        """Get teams from bootstrap data (excludes 'All Teams' option)."""
        return self.get_teams(include_all=False)

    @property
    def current_season_id(self) -> str | None:
        """Get current season ID from bootstrap data."""
        return self.get_current_season_id()

    @property
    def current_league_id(self) -> str | None:
        """Get current league ID from bootstrap data."""
        return self.get_current_league_id()

    # ========================================================================
    # League-Aware Bootstrap Extraction Methods
    # ========================================================================

    def get_current_season_id(self) -> str | None:
        return self._bootstrap.get("current_season_id")

    def get_current_league_id(self) -> str | None:
        return self._bootstrap.get("current_league_id")

    def get_teams(self, include_all: bool = False) -> list[dict]:
        key = "teams" if include_all else "teamsNoAll"
        return self._bootstrap.get(key, [])

    def _build_team_lookup_dicts(self) -> None:
        """Build id→team and code→team dicts once from the full team list."""
        teams = self.get_teams(include_all=True)
        self._team_by_id = {str(t.get("id")): t for t in teams}
        self._team_by_code = {
            t.get("team_code", "").upper(): t
            for t in teams
            if t.get("team_code")
        }

    def get_team_by_id(self, team_id: str | int) -> dict | None:
        if self._team_by_id is None:
            self._build_team_lookup_dicts()
        return self._team_by_id.get(str(team_id))  # type: ignore[union-attr]

    def get_team_by_code(self, team_code: str) -> dict | None:
        if self._team_by_code is None:
            self._build_team_lookup_dicts()
        return self._team_by_code.get(  # type: ignore[union-attr]
            team_code.strip().upper()
        )

    def get_seasons(self, season_type: Literal["all", "regular", "playoff"] = "all") -> list[dict]:
        b = self._bootstrap
        regular = b.get("regularSeasons", [])
        playoff = b.get("playoffSeasons", [])
        all_seasons = b.get("seasons", [])

        # QMJHL and WHL never populate playoffSeasons or the combined seasons list in
        # their bootstrap responses. Lazily probe the ID gaps between regular seasons to
        # discover playoff/preseason IDs that the API omits.
        if not playoff and not all_seasons and self.league in ('qmjhl', 'whl'):
            if self._extra_seasons is None:
                self._extra_seasons = self._scan_gap_seasons()
            playoff = [s for s in self._extra_seasons if s.get('_season_type') == 'playoff']
            all_seasons = regular + self._extra_seasons

        if season_type == "regular":
            return regular
        if season_type == "playoff":
            return playoff
        return all_seasons if all_seasons else regular + playoff

    def get_current_season(self) -> dict | None:
        sid = self.get_current_season_id()
        if not sid:
            return None
        for season in self.get_seasons("all"):
            if str(season.get("id")) == str(sid):
                return season
        return None

    def get_conferences(self, include_all: bool = True) -> list[dict]:
        key = "conferencesAll" if include_all else "conferences"
        return self._bootstrap.get(key, [])

    def get_divisions(self, include_all: bool = True) -> list[dict]:
        key = "divisionsAll" if include_all else "divisions"
        return self._bootstrap.get(key, [])

    def get_positions(self, normalize: bool = True) -> list[dict]:
        positions = self._bootstrap.get("positions", [])
        if not normalize or self.league != "pwhl":
            return positions
        normalized = []
        for p in positions:
            p = dict(p)
            if p.get("name") == "Defenders":
                p["name"] = "Defencemen"
            normalized.append(p)
        return normalized

    def get_goalie_filters(self) -> list[dict]:
        return self._bootstrap.get("goalies", [])

    def get_first_season_year(self) -> str | None:
        return self._bootstrap.get("first_season_year")

    def is_bilingual(self) -> bool:
        return "fr" in self._bootstrap.get("svfLanguages", [])

    def get_league_metadata(self) -> dict:
        leagues = self._bootstrap.get("leagues", [])
        for league in leagues:
            if league.get("code") == self.league:
                return dict(league)
        if leagues:
            return dict(leagues[0])
        return {
            "id": None,
            "name": self.league.upper(),
            "short_name": self.league.upper(),
            "code": self.league,
            "logo_image": "",
        }

    def get_config_flag(self, key: str, default=False):
        config = self._bootstrap.get("svfConfig", {})
        return config.get(key, default)

    def get_player_no_pic_override(self) -> str | None:
        return self._bootstrap.get("playerNoPicLogoOverride")

    def is_playoffs_active(self) -> bool:
        return bool(self._bootstrap.get("playoffSeasons"))

    def get_show_expanded_goalies(self) -> bool:
        return bool(self._bootstrap.get("showExpandedGoaliesOption"))

    def _resolve_season(self, season: int | None = None) -> int:
        """Resolve an omitted season from league metadata, with a logged fallback."""
        if season is not None:
            return season
        if self.league == "nhl":
            try:
                data = self._fetch(build_nhl_seasons_url(), cache_ttl=CACHE_TTL["standings"])
                seasons = data.get("data", []) if isinstance(data, dict) else []
                if not isinstance(seasons, list):
                    seasons = []
                candidates = [
                    int(item["id"]) for item in seasons
                    if isinstance(item, dict)
                    and str(item.get("id", "")).isdigit()
                    and isinstance(item.get("startDate"), str)
                    and item["startDate"][:10] <= date.today().isoformat()
                ]
                if candidates:
                    return max(candidates)
            except APIError as exc:
                LOG.warning("Could not retrieve NHL season metadata: %s", exc)
        else:
            regular = self._bootstrap.get("regularSeasons", [])
            candidates = [
                item for item in regular
                if isinstance(item, dict) and str(item.get("id", "")).isdigit()
            ]
            if candidates:
                dated = [
                    (int(match.group()), int(item["id"]))
                    for item in candidates
                    if (match := re.search(r"\b(?:19|20)\d{2}\b", str(item.get("name", ""))))
                ]
                if dated:
                    return max(dated)[1]
                LOG.warning("Regular-season metadata for %s has no recognizable year; selecting highest ID", self.league)
                return max(int(item["id"]) for item in candidates)
        LOG.warning(
            "No usable regular-season metadata for %s; using configured season %s",
            self.league, self.config.default_season,
        )
        return self.config.default_season

    def _get_season_bootstrap(self, season: int | None = None) -> dict:
        if season is None:
            season = self._resolve_season()

        current_season = self.get_current_season_id()
        if str(season) == str(current_season) or not self.bootstrap_data:
            return self._bootstrap

        try:
            data = self.bootstrap(season=season)
            return data.get(self.league, data)
        except Exception as e:
            LOG.warning(
                "Failed to fetch bootstrap for %s season %s, falling back to "
                "current-season metadata — enrichment may be inaccurate: %s",
                self.league, season, e,
            )
            return self._bootstrap

    def _nhl_teams_by_season_url(self, season: int) -> str:
        """Select standings on or after the season start, but never in the future."""
        today = date.today().isoformat()
        january = f"{int(str(season)[:4]) + 1}-01-01"
        data = self._fetch(build_nhl_seasons_url(), cache_ttl=CACHE_TTL["standings"])
        seasons = data.get("data", []) if isinstance(data, dict) else []
        if not isinstance(seasons, list):
            raise APIError("Invalid NHL season metadata response")
        match = next(
            (item for item in seasons if isinstance(item, dict) and str(item.get("id")) == str(season)),
            None,
        )
        start = match.get("startDate") if match else None
        if not isinstance(start, str) or len(start) < 10:
            raise APIError(f"Cannot determine start date for NHL season {season}")
        if start[:10] > today:
            raise ValueError(f"NHL season {season} has not started")
        return build_teams_by_season_url(self.config, season, as_of=min(today, max(january, start[:10])))

    def _nhl_schedule_weeks(self, season: int) -> tuple[list[dict], date, date]:
        metadata = self._fetch(build_nhl_seasons_url(), cache_ttl=CACHE_TTL["standings"])
        seasons = metadata.get("data") if isinstance(metadata, dict) else None
        if not isinstance(seasons, list):
            raise APIError("Invalid NHL season metadata response")
        record = next(
            (item for item in seasons if isinstance(item, dict) and str(item.get("id")) == str(season)),
            None,
        )
        if record is None:
            raise ValueError(f"NHL season {season} was not found in season metadata")
        try:
            start_value = record.get("preseasonStartdate") or record["startDate"]
            start = date.fromisoformat(start_value[:10])
            end = date.fromisoformat(record["endDate"][:10])
        except (KeyError, TypeError, ValueError) as exc:
            raise APIError(f"Invalid date range for NHL season {season}") from exc
        if end < start:
            raise APIError(f"Invalid date range for NHL season {season}")

        weeks = []
        current = start
        while current <= end:
            url = f"{self.config.base_url}/v1/schedule/{current.isoformat()}"
            week = self._fetch(url, cache_ttl=CACHE_TTL["schedule"])
            if not isinstance(week, dict) or not isinstance(week.get("gameWeek"), list):
                raise APIError(f"Invalid NHL schedule response for {current}")
            days = week["gameWeek"]
            if len(days) != 7 or any(
                not isinstance(day, dict)
                or day.get("date") != (current + timedelta(days=index)).isoformat()
                or not isinstance(day.get("games"), list)
                for index, day in enumerate(days)
            ):
                raise APIError(f"Incomplete NHL schedule week for {current}")
            weeks.append(week)
            current += timedelta(days=7)
        return weeks, start, end

    def _nhl_all_schedule(self, season: int, *, raw: bool) -> dict:
        weeks, start, end = self._nhl_schedule_weeks(season)
        if raw:
            return {"season": season, "weeks": weeks}

        games = []
        seen: set[int] = set()
        for week in weeks:
            for day in week["gameWeek"]:
                if not isinstance(day, dict) or not isinstance(day.get("games"), list):
                    raise APIError("Invalid NHL schedule day response")
                try:
                    game_date = date.fromisoformat(day["date"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise APIError("Invalid NHL schedule date") from exc
                if not start <= game_date <= end:
                    continue
                for game in day["games"]:
                    if not isinstance(game, dict) or not isinstance(game.get("id"), int) or "season" not in game:
                        raise APIError("Invalid NHL schedule game response")
                    if str(game["season"]) != str(season) or game["id"] in seen:
                        continue
                    games.append({**game, "gameDate": game.get("gameDate", day["date"])})
                    seen.add(game["id"])
        if not games:
            LOG.warning("No NHL games found for season %s", season)
        return {"games": games}

    def _nhl_all_player_stats(self, season: int, position: str, *, raw: bool, **filters) -> dict:
        standings_url = self._nhl_teams_by_season_url(season)
        standings = self._fetch(standings_url, cache_ttl=CACHE_TTL["standings"])
        teams = standings.get("standings") if isinstance(standings, dict) else None
        if not isinstance(teams, list) or not teams:
            raise APIError(f"Could not determine NHL teams for season {season}")
        responses = []
        seen: set[str] = set()
        for team in teams:
            abbrev = team.get("teamAbbrev") if isinstance(team, dict) else None
            code = abbrev.get("default") if isinstance(abbrev, dict) else None
            if not isinstance(code, str) or not code:
                raise APIError(f"Invalid NHL team abbreviation for season {season}")
            if code in seen:
                raise APIError(f"Duplicate NHL team abbreviation {code} for season {season}")
            seen.add(code)
            url = build_stats_url("nhl", self.config, season, code, position, **filters)
            response = self._fetch(url, cache_ttl=CACHE_TTL["stats"])
            if (not isinstance(response, dict) or not isinstance(response.get(position), list)
                    or not all(isinstance(player, dict) for player in response[position])):
                raise APIError(f"Invalid NHL {position} response for team {code} season {season}")
            responses.append({"team": code, "response": response})
        if raw:
            return {"season": season, "teams": responses}
        return {position: [
            {**player, "team_code": entry["team"]}
            for entry in responses
            for player in entry["response"][position]
        ]}

    def _stamp(self, df: pd.DataFrame) -> pd.DataFrame:
        """Add lineage columns (scraped_at, league) to any silver-layer DataFrame.

        Called at the end of every data method that returns a DataFrame.
        PBP already gets these columns from transform._add_metadata().
        """
        from datetime import datetime, timezone
        if 'scraped_at' not in df.columns:
            df['scraped_at'] = datetime.now(timezone.utc).isoformat()
        if 'league' not in df.columns:
            df['league'] = self.league
        return df

    @staticmethod
    def _to_snake_case(name: str) -> str:
        text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
        text = re.sub(r"[^0-9A-Za-z]+", "_", text)
        return text.strip("_").lower()

    def _normalize_public_dataframe(
        self,
        df: pd.DataFrame,
        surface: str,
        *,
        stamp: bool = True,
    ) -> pd.DataFrame:
        """Normalize a public DataFrame to snake_case and validate its contract."""
        out = df.copy()
        if stamp:
            out = self._stamp(out)
        rename_map: dict[Any, str] = {}
        unnamed_counter = 0
        drop_columns: list[Any] = []
        for column in out.columns:
            normalized = self._to_snake_case(str(column))
            if normalized:
                rename_map[column] = normalized
                continue
            series = out[column]
            if series.isna().all():
                drop_columns.append(column)
                continue
            unnamed_counter += 1
            rename_map[column] = f"unnamed_{unnamed_counter}"

        if drop_columns:
            out = out.drop(columns=drop_columns)
        out = out.rename(columns=rename_map)
        semantic_renames = {
            "tp_jersey_number": "jersey_number",
            "time_stamp": "time_stamp",
        }
        out = out.rename(columns={k: v for k, v in semantic_renames.items() if k in out.columns})
        # Deduplicate columns that arise from both top-level and details expansion
        # sharing the same name after snake_casing; keep the first occurrence.
        if out.columns.duplicated().any():
            out = out.loc[:, ~out.columns.duplicated(keep='first')]
        out = normalize_public_table(out, surface)
        validate_public_table(out, surface)
        return out

    # ========================================================================
    # Core Methods
    # ========================================================================

    def play_by_play(
        self,
        game_id: int,
        nhlify: bool = True,
        raw: bool = False,
        season_id: int | None = None,
        is_playoff: bool = False,
    ) -> pd.DataFrame | dict:
        """Get play-by-play data.

        Parameters:
        - raw: If True, return the unprocessed API response dict instead of a DataFrame.
        - season_id: League-specific season ID (e.g. 90 for AHL 2024-25).
          Used to look up the correct OT length for leagues where the format
          has changed over time. Defaults to the latest regular season from metadata.
        - is_playoff: Set True for playoff games so OT game_seconds are
          computed with 20-min periods instead of the regular-season OT length.
        """
        game_id = validate_game_id(game_id)
        if season_id is not None:
            validate_season(season_id, self.league)
        url = build_pbp_url(self.league, self.config, game_id)
        data = self._fetch(url, cache_ttl=CACHE_TTL['pbp'])

        if raw:
            return data

        resolved_season = (
            self.config.default_season
            if self.league == "nhl" and season_id is None
            else self._resolve_season(season_id)
        )

        # For NHL, extract the home team ID so score_home/score_away are
        # populated correctly (NHL events use eventOwnerTeamId, not a
        # 'home' flag as HockeyTech feeds do).
        home_team_id: int | None = None
        nhl_team_abbrevs: dict[int, str] = {}
        if self.league == 'nhl' and isinstance(data, dict):
            home_team_id = (data.get('homeTeam') or {}).get('id')
            # Build a local id→abbrev map from the game header so we can
            # populate team_code without an extra API call.
            for side in ('homeTeam', 'awayTeam'):
                t = data.get(side) or {}
                tid = t.get('id')
                abbrev = t.get('abbrev')
                if tid and abbrev:
                    nhl_team_abbrevs[int(tid)] = abbrev

        events = parse_pbp(self.league, self.config.pbp_style, data)
        df = transform_pbp(
            events,
            self.league,
            nhlify=nhlify,
            game_id=game_id,
            season_id=resolved_season,
            is_playoff=is_playoff,
            home_team_id=home_team_id,
        )
        # Populate team_code from the game-header id→abbrev map.
        if nhl_team_abbrevs and 'eventOwnerTeamId' in df.columns:
            df['team_code'] = pd.to_numeric(df['eventOwnerTeamId'], errors='coerce') \
                .map(nhl_team_abbrevs)
        return self._normalize_public_dataframe(df, "play_by_play")

    def player_stats(
        self,
        season: int | None = None,
        team: str = 'all',
        position: Literal['skaters', 'goalies'] = 'skaters',
        raw: bool = False,
        **filters,
    ) -> pd.DataFrame | dict:
        """Get player statistics.

        Parameters:
        - raw: Return the API response, or a team/response envelope for NHL team='all'.
        """
        season = self._resolve_season(season)
        validate_season(season, self.league)
        limit = None
        if self.league == 'nhl':
            limit = filters.pop("limit", None)
            if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
                raise ValueError("NHL stats limit must be a nonnegative integer")
        if self.league == 'nhl' and str(team).strip().lower() == 'all':
            if position not in ('skaters', 'goalies'):
                raise ValueError("NHL position must be 'skaters' or 'goalies'")
            unsupported = set(filters) - {"session"}
            if unsupported:
                raise ValueError(f"Unsupported NHL stats filters: {', '.join(sorted(unsupported))}")
            data = self._nhl_all_player_stats(int(season), position, raw=raw, **filters)
        else:
            url = build_stats_url(self.league, self.config, season, team, position, **filters)
            data = self._fetch(url, cache_ttl=CACHE_TTL['stats'])

        if raw:
            return data

        players = parse_stats(self.league, data, position)
        df = pd.json_normalize(players)
        if self.league == 'nhl' and limit is not None:
            df = df.head(limit).copy()

        if self.league != 'nhl':
            season_bootstrap = self._get_season_bootstrap(season)
            df = enrich_stats(df, self.league, season_bootstrap, season)
        return self._normalize_public_dataframe(df, "player_stats")

    def schedule(self, team: str = 'all', season: int | None = None, raw: bool = False, **filters) -> pd.DataFrame | dict:
        """Get team schedule.

        Parameters:
        - raw: Return the API response, or a weekly-response envelope for NHL team='all'.
        """
        season = self._resolve_season(season)
        validate_season(season, self.league)
        if self.league == 'nhl' and str(team).strip().lower() == 'all':
            if filters:
                raise ValueError(f"Unsupported NHL schedule filters: {', '.join(sorted(filters))}")
            data = self._nhl_all_schedule(int(season), raw=raw)
        else:
            url = build_schedule_url(self.league, self.config, team, season, **filters)
            data = self._fetch(url, cache_ttl=CACHE_TTL['schedule'])

        if raw:
            return data

        games = parse_schedule(self.league, data)
        df = pd.json_normalize(games)

        if self.league != 'nhl':
            season_bootstrap = self._get_season_bootstrap(season)
            df = self._format_hockeytech_schedule(df)
            df = enrich_schedule(df, season_bootstrap, season, self.league)
        else:
            # Map NHL API fields to canonical schema columns.
            if 'id' in df.columns and ('game_id' not in df.columns or df['game_id'].isna().all()):
                df['game_id'] = df['id']
            if 'gameDate' in df.columns and ('date' not in df.columns or df['date'].isna().all()):
                df['date'] = df['gameDate']
            elif 'game_date' in df.columns and ('date' not in df.columns or df['date'].isna().all()):
                df['date'] = df['game_date']
            if 'homeTeam.abbrev' in df.columns and ('home_team' not in df.columns or df['home_team'].isna().all()):
                df['home_team'] = df['homeTeam.abbrev']
            elif 'home_team_abbrev' in df.columns and ('home_team' not in df.columns or df['home_team'].isna().all()):
                df['home_team'] = df['home_team_abbrev']
            if 'awayTeam.abbrev' in df.columns and ('away_team' not in df.columns or df['away_team'].isna().all()):
                df['away_team'] = df['awayTeam.abbrev']
            elif 'away_team_abbrev' in df.columns and ('away_team' not in df.columns or df['away_team'].isna().all()):
                df['away_team'] = df['away_team_abbrev']
        return self._normalize_public_dataframe(df, "schedule")

    def roster(self, team: str, season: int | None = None, raw: bool = False) -> pd.DataFrame | dict:
        """Get team roster.

        Parameters:
        - team: Numeric team ID or team abbreviation code (e.g. 'MTL' for NHL, '54' or 'Rou' for QMJHL).
          Non-numeric codes are automatically resolved to numeric IDs via bootstrap data.
        - raw: If True, return the unprocessed API response dict instead of a DataFrame.
        """
        season = self._resolve_season(season)
        validate_season(season, self.league)

        # HockeyTech roster endpoint requires a numeric team_id; resolve abbreviation codes.
        if self.league != 'nhl' and not str(team).lstrip('-').isdigit():
            resolved = self.get_team_by_code(str(team))
            if resolved:
                team = resolved['id']
            else:
                LOG.warning(
                    "Team code %r could not be resolved to a numeric ID "
                    "(bootstrap may be empty or the code is invalid). "
                    "Passing it raw to the API — the request will likely fail.",
                    team,
                )

        url = build_roster_url(self.league, self.config, team, season)
        data = self._fetch(url, cache_ttl=CACHE_TTL['roster'])

        if raw:
            return data

        players = parse_roster(self.league, data)
        if not players:
            LOG.warning(
                "Roster response contains no players for %s team %s season %s",
                self.league, team, season,
            )
        df = pd.json_normalize(players)

        if self.league != 'nhl':
            season_bootstrap = self._get_season_bootstrap(season)
            df = enrich_roster(df, season_bootstrap, season, self.league, team)
        return self._normalize_public_dataframe(df, "roster")

    def standings(self, season: int | None = None, raw: bool = False, **filters) -> pd.DataFrame | dict:
        """Get league standings.

        Parameters:
        - raw: If True, return the unprocessed API response dict instead of a DataFrame.
        """
        if self.league != 'nhl':
            season = self._resolve_season(season)
        if season is not None:
            validate_season(season, self.league)
        url = build_standings_url(self.league, self.config, season, **filters)
        data = self._fetch(url, cache_ttl=CACHE_TTL['standings'])

        if raw:
            return data

        teams = parse_standings(self.league, data)
        df = pd.json_normalize(teams)

        if self.league != 'nhl':
            season_bootstrap = self._get_season_bootstrap(season)
            df = enrich_standings(df, season_bootstrap, season, self.league)
        else:
            # Map NHL API fields to canonical schema columns.
            nhl_standings_map = {
                'teamAbbrev.default': 'team_code',
                'teamName.default': 'team_name',
            }
            for src, dst in nhl_standings_map.items():
                if src in df.columns and (dst not in df.columns or df[dst].isna().all()):
                    df[dst] = df[src]
        return self._normalize_public_dataframe(df, "standings")

    def player_profile(self, player_id: int, season: int | None = None, stats_type: str = "standard", raw: bool = False) -> dict:
        """Get a player's profile page from the HockeyTech API (non-NHL only).

        Returns a dict with keys: 'info' (bio), 'careerStats', 'seasonStats',
        'gameByGame', and potentially 'shotLocations'.

        Parameters:
        - player_id: HockeyTech player ID
        - season: Season ID. Defaults to the league's current season.
        - stats_type: 'standard' (default, includes stats) or 'bio' (bio only)
        - raw: If True, return the unprocessed API response dict instead.
        """
        if self.league == 'nhl':
            raise NotImplementedError(
                "player_profile() is for non-NHL leagues. "
                "Use player_landing() or player_game_log() for NHL."
            )
        season = self._resolve_season(season)
        url = build_player_page_url(self.config, player_id, season, stats_type)
        data = self._fetch(url, cache_ttl=CACHE_TTL['stats'])

        if raw:
            return data

        return parse_player_page(data)

    # ========================================================================
    # Raw Access
    # ========================================================================

    def url_for(self, data_type: str, **kwargs) -> str:
        """Return the URL that would be fetched for a given data type.

        Useful for debugging, curl inspection, or building custom HTTP requests.
        See _build_url for the full list of supported data_type values.

        Examples:
            scraper.url_for('pbp', game_id=2023020001)
            scraper.url_for('standings', season=90)
            scraper.url_for('html_pbp', game_id=2023020001)
            scraper.url_for('draft', year=2024, round=1)
            scraper.url_for('player_game_log', player_id=8478402, season=20232024)
        """
        return self._build_url(data_type, **kwargs)

    def fetch_raw(self, data_type: str, **kwargs) -> dict:
        """Fetch the raw API response dict for a given data type, bypassing all parsing.

        Returns the unprocessed JSON exactly as the API sends it, with caching
        and rate limiting still applied. Use url_for() to inspect the URL first,
        or raw_source() to bypass the cache and get the true wire payload.

        See _build_url for the full list of supported data_type values.

        Examples:
            scraper.fetch_raw('pbp', game_id=2023020001)
            scraper.fetch_raw('player_profile', player_id=8478402)
            scraper.fetch_raw('standings', season=90, context='home')
            scraper.fetch_raw('team_stats', team='MTL', season=20252026)
        """
        url = self._build_url(data_type, **kwargs)
        return self._fetch(url, cache_ttl=0)

    # ========================================================================
    # Convenience Aliases
    # ========================================================================

    def scrape_pbp(self, game_id: int, **kwargs) -> pd.DataFrame:
        """Deprecated alias for play_by_play(). Use play_by_play() instead."""
        warnings.warn(
            "scrape_pbp() is deprecated; use play_by_play() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.play_by_play(game_id, **kwargs)

    def scrape_game_pbp(self, game_id: int, **kwargs) -> pd.DataFrame:
        """Deprecated alias for play_by_play(). Use play_by_play() instead."""
        warnings.warn(
            "scrape_game_pbp() is deprecated; use play_by_play() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.play_by_play(game_id, **kwargs)

    def scrape_schedule(self, team: str = 'all', season: int | None = None, **kwargs) -> pd.DataFrame | dict:
        """Alias for schedule()."""
        return self.schedule(team, season, **kwargs)

    def scrape_roster(self, team: str, season: int | None = None, raw: bool = False) -> pd.DataFrame | dict:
        """Alias for roster()."""
        return self.roster(team, season, raw=raw)

    def scrape_standings(self, season: int | None = None, **kwargs) -> pd.DataFrame | dict:
        """Alias for standings()."""
        return self.standings(season, **kwargs)

    def scrape_skaters(self, season: int | None = None, team: str = 'all', **kwargs) -> pd.DataFrame | dict:
        """Get skater stats."""
        return self.player_stats(season, team, position='skaters', **kwargs)

    def scrape_goalies(self, season: int | None = None, team: str = 'all', **kwargs) -> pd.DataFrame | dict:
        """Get goalie stats."""
        return self.player_stats(season, team, position='goalies', **kwargs)

    def scrape_teams(self, source: str = "calendar", raw: bool = False) -> pd.DataFrame | dict:
        """Get NHL team data from various public endpoints.

        Parameters:
        - source: One of ["calendar", "franchise", "records"]
          - "calendar": active teams from the schedule calendar (default)
          - "franchise": franchise list with first/last season from stats REST API
          - "records": franchise list with full team details and logos from records API
        - raw: If True, return the unprocessed API response dict instead of a DataFrame.
        """
        if self.league != 'nhl':
            raise NotImplementedError("scrape_teams() with source is only available for NHL.")

        from .urls import (
            build_nhl_franchise_url,
            build_nhl_records_franchise_url,
            build_nhl_schedule_calendar_url,
        )

        source_urls = {
            "calendar": build_nhl_schedule_calendar_url(),
            "franchise": build_nhl_franchise_url(),
            "records": build_nhl_records_franchise_url(),
        }

        if source not in source_urls:
            raise ValueError(f"Invalid source '{source}'. Must be one of: {list(source_urls)}")

        url = source_urls[source]
        data = self._fetch(url, cache_ttl=CACHE_TTL['standings'])

        if raw:
            return data

        if isinstance(data, dict) and "data" in data:
            records = data["data"]
        elif isinstance(data, dict) and "teams" in data:
            records = data["teams"]
        elif isinstance(data, list):
            records = data
        else:
            records = [data]

        df = pd.json_normalize(records)
        df['source'] = source
        df['league'] = self.league

        # Map source-specific field names to canonical schema columns
        field_map = {
            "abbrev": "team_code",        # calendar
            "triCode": "team_code",       # franchise / records
            "teamAbbrev": "team_code",    # records
            "name.default": "name",       # calendar
            "fullName": "name",           # franchise / records
        }
        for src_col, dst_col in field_map.items():
            if src_col in df.columns:
                if dst_col not in df.columns or df[dst_col].isna().all():
                    df[dst_col] = df[src_col]

        if "name" in df.columns:
            if "team_name" not in df.columns or df["team_name"].isna().all():
                df["team_name"] = df["name"]
        if source == "calendar" and "id" in df.columns:
            df["team_id"] = df["id"]
        elif source in {"franchise", "records"}:
            if "id" in df.columns:
                df["franchise_id"] = df["id"]
            if "mostRecentTeamId" in df.columns:
                df["team_id"] = df["mostRecentTeamId"]

        return self._normalize_public_dataframe(df, "teams")

    def teams_by_season(self, season: int | None = None, raw: bool = False) -> pd.DataFrame | dict | list:
        """Get teams for a specific season.

        Parameters:
        - raw: If True, return the unprocessed API response (dict for NHL, list for non-NHL).
        """
        season = self._resolve_season(season)
        validate_season(season, self.league)

        if self.league == 'nhl':
            url = self._nhl_teams_by_season_url(season)
            data = self._fetch(url, cache_ttl=CACHE_TTL['standings'])
            if raw:
                return data
            df = pd.json_normalize(data.get('standings', []))
            for source, target in (('teamAbbrev.default', 'team_code'), ('teamName.default', 'team_name')):
                if source in df.columns:
                    df[target] = df[source]
            df['season'] = str(season)
            df['league'] = self.league
            return self._normalize_public_dataframe(df, "teams_by_season")

        season_bootstrap = self._get_season_bootstrap(season)
        if raw:
            return season_bootstrap
        teams = season_bootstrap.get("teamsNoAll", season_bootstrap.get("teams", []))
        df = pd.json_normalize(teams)
        if "id" in df.columns and "team_id" not in df.columns:
            df["team_id"] = df["id"]
        if "name" in df.columns and "team_name" not in df.columns:
            df["team_name"] = df["name"]
        df['season'] = str(season)
        df['league'] = self.league
        return self._normalize_public_dataframe(df, "teams_by_season")

    def seasons(self, season_type: Literal["all", "regular", "playoff"] = "all", raw: bool = False) -> pd.DataFrame | dict | list:
        """Get seasons data for the league.

        Parameters:
        - raw: If True, return the unprocessed API response (dict for NHL, list for non-NHL).
        """
        if self.league == 'nhl':
            from .urls import build_nhl_seasons_url
            url = build_nhl_seasons_url()
            data = self._fetch(url, cache_ttl=CACHE_TTL['standings'])
            if raw:
                return data
            df = pd.json_normalize(data.get('data', []))
            df['league'] = self.league
            return self._normalize_public_dataframe(df, "seasons")

        if raw:
            return self.bootstrap_data or {}
        seasons_list = self.get_seasons(season_type)
        df = pd.json_normalize(seasons_list)
        df['league'] = self.league
        return self._normalize_public_dataframe(df, "seasons")

    # ========================================================================
    # Bootstrap / Configuration
    # ========================================================================

    def bootstrap(
        self,
        game_id: int | None = None,
        season: str = 'latest',
        page_name: str = 'scorebar',
        **filters,
    ) -> dict:
        """Get bootstrap/configuration data for the league (non-NHL only)."""
        if self.league == 'nhl':
            raise NotImplementedError("Bootstrap endpoint not available for NHL.")

        url = build_bootstrap_url(self.config, game_id, season, page_name, **filters)
        return self._fetch(url, cache_ttl=CACHE_TTL['standings'])

    # ========================================================================
    # Batch Operations
    # ========================================================================

    def _run_with_batch_retry(
        self,
        game_id: int,
        operation: Any,
        *,
        max_retries: int,
        retry_delay: float,
    ) -> pd.DataFrame:
        """Run one game scrape with bounded retry for transient scraper errors."""
        for attempt in range(1, max_retries + 2):
            try:
                return operation(game_id)
            except _RETRYABLE_BATCH_EXCEPTIONS as exc:
                if attempt > max_retries:
                    raise
                wait_seconds = retry_delay * attempt if retry_delay > 0 else 0
                LOG.warning(
                    "Retrying game %s after transient error (attempt %d/%d): %s",
                    game_id,
                    attempt,
                    max_retries + 1,
                    exc,
                )
                if wait_seconds > 0:
                    import time
                    time.sleep(wait_seconds)

    def scrape_multiple_games(
        self,
        game_ids: list[int],
        max_workers: int = 4,
        return_errors: bool = False,
        max_retries: int = 1,
        retry_delay: float = 1.0,
        **kwargs,
    ) -> pd.DataFrame | ScrapeResult:
        """Scrape multiple games in parallel.

        Parameters:
        - game_ids: List of game IDs to scrape.
        - max_workers: Number of parallel threads (default 4). Keep low for
          non-NHL leagues to avoid hitting HockeyTech rate limits.
        - **kwargs: Forwarded to play_by_play() (e.g. nhlify, season_id).

        Returns:
        - pd.DataFrame by default for backward compatibility
        - ScrapeResult when return_errors=True
        """
        dfs: list[pd.DataFrame] = []
        errors: list[tuple[int, Exception]] = []
        missing: list[int] = []

        def _fetch(game_id: int) -> pd.DataFrame:
            return self._run_with_batch_retry(
                game_id,
                lambda gid: self.play_by_play(gid, **kwargs),
                max_retries=max_retries,
                retry_delay=retry_delay,
            )

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_id = {executor.submit(_fetch, gid): gid for gid in game_ids}
            for future in as_completed(future_to_id):
                gid = future_to_id[future]
                try:
                    df = future.result()
                    if df.empty:
                        missing.append(gid)
                    else:
                        dfs.append(df)
                except Exception as e:
                    LOG.warning("Failed to scrape game %s: %s", gid, e)
                    errors.append((gid, e))

        if errors:
            LOG.warning(
                "%d/%d games failed: %s",
                len(errors),
                len(game_ids),
                [gid for gid, _ in errors],
            )
        if missing:
            LOG.warning("%d/%d games returned no data: %s", len(missing), len(game_ids), missing)

        data = pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()
        if return_errors:
            return ScrapeResult(data=data, errors=errors, missing=missing)
        return data

    async def play_by_play_async(
        self,
        game_id: int,
        nhlify: bool = True,
        season_id: int | None = None,
        is_playoff: bool = False,
    ) -> pd.DataFrame:
        """Async variant of play_by_play() for use in async collection pipelines."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: self.play_by_play(
                game_id,
                nhlify=nhlify,
                season_id=season_id,
                is_playoff=is_playoff,
            ),
        )

    async def scrape_multiple_games_async(
        self,
        game_ids: list[int],
        concurrency: int = 8,
        max_retries: int = 1,
        retry_delay: float = 1.0,
        **kwargs,
    ) -> ScrapeResult:
        """Async batch collection — runs play_by_play_async() with bounded concurrency.

        Parameters:
        - game_ids: List of game IDs to scrape.
        - concurrency: Maximum simultaneous coroutines (default 8).
        - **kwargs: Forwarded to play_by_play().
        """
        if concurrency < 1:
            raise ValueError("concurrency must be positive")
        semaphore = asyncio.Semaphore(concurrency)
        dfs: list[pd.DataFrame] = []
        errors: list[tuple[int, Exception]] = []
        missing: list[int] = []

        async def _fetch(gid: int) -> None:
            async with semaphore:
                for attempt in range(1, max_retries + 2):
                    try:
                        df = await self.play_by_play_async(gid, **kwargs)
                        if df.empty:
                            missing.append(gid)
                        else:
                            dfs.append(df)
                        return
                    except _RETRYABLE_BATCH_EXCEPTIONS as exc:
                        if attempt > max_retries:
                            LOG.warning("Failed to scrape game %s: %s", gid, exc)
                            errors.append((gid, exc))
                            return
                        wait_seconds = retry_delay * attempt if retry_delay > 0 else 0
                        LOG.warning(
                            "Retrying game %s after transient error (attempt %d/%d): %s",
                            gid,
                            attempt,
                            max_retries + 1,
                            exc,
                        )
                        if wait_seconds > 0:
                            await asyncio.sleep(wait_seconds)
                    except Exception as exc:
                        LOG.warning("Failed to scrape game %s: %s", gid, exc)
                        errors.append((gid, exc))
                        return

        await asyncio.gather(*[_fetch(gid) for gid in game_ids])
        data = pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()
        return ScrapeResult(data=data, errors=errors, missing=missing)

    def scrape_game_bundle(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        include_replay_features: bool = False,
    ) -> GameBundle:
        """Return a stable bundle of game tables for downstream storage or ML work."""
        return client_dataset.scrape_game_bundle(
            self,
            game_id,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
        )

    def game_pbp(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
    ) -> pd.DataFrame:
        """Return the play-by-play DataFrame for a single game.

        Shorthand for ``scrape_game_bundle(game_id).tables["pbp"]``.
        """
        df = self.scrape_game_bundle(game_id, add_goal_replay=add_goal_replay).tables["pbp"]
        return self._normalize_public_dataframe(df, "game_pbp", stamp=False)

    def pbp_analytics_tables(
        self,
        pbp: pd.DataFrame,
        *,
        focus_team: str | None = None,
        combo_n_team: int = 2,
        combo_m_opp: int = 0,
        combo_min_toi: int = 15,
        include_goalies: bool = False,
        rates: bool = False,
    ) -> PBPAnalyticsTables:
        """Build NHL legacy analytics tables from one `game_pbp()` DataFrame."""
        self._nhl_only("pbp_analytics_tables")
        return build_nhl_pbp_analytics_tables(
            pbp,
            focus_team=focus_team,
            combo_n_team=combo_n_team,
            combo_m_opp=combo_m_opp,
            combo_min_toi=combo_min_toi,
            include_goalies=include_goalies,
            rates=rates,
        )

    def game_pbp_analytics(
        self,
        game_id: int | str,
        *,
        add_goal_replay: bool = False,
        focus_team: str | None = None,
        combo_n_team: int = 2,
        combo_m_opp: int = 0,
        combo_min_toi: int = 15,
        include_goalies: bool = False,
        rates: bool = False,
    ) -> PBPAnalyticsTables:
        """Fetch one NHL game PBP and build the legacy analytics tables from it."""
        self._nhl_only("game_pbp_analytics")
        pbp = self.game_pbp(game_id, add_goal_replay=add_goal_replay)
        return self.pbp_analytics_tables(
            pbp,
            focus_team=focus_team,
            combo_n_team=combo_n_team,
            combo_m_opp=combo_m_opp,
            combo_min_toi=combo_min_toi,
            include_goalies=include_goalies,
            rates=rates,
        )

    def historical_pbp_analytics(
        self,
        game_ids: Iterable[int | str],
        *,
        max_workers: int = 4,
        add_goal_replay: bool = False,
        focus_team: str | None = None,
        combo_n_team: int = 2,
        combo_m_opp: int = 0,
        combo_min_toi: int = 15,
        include_goalies: bool = False,
        rates: bool = False,
        strict: bool = False,
    ) -> HistoricalPBPAnalyticsTables:
        """Build and aggregate NHL PBP analytics tables across many games."""
        self._nhl_only("historical_pbp_analytics")
        tables_by_game: list[PBPAnalyticsTables] = []
        failures: list[tuple[str, Exception]] = []

        def _build(game_id: int | str) -> PBPAnalyticsTables:
            return self.game_pbp_analytics(
                game_id,
                add_goal_replay=add_goal_replay,
                focus_team=focus_team,
                combo_n_team=combo_n_team,
                combo_m_opp=combo_m_opp,
                combo_min_toi=combo_min_toi,
                include_goalies=include_goalies,
                rates=rates,
            )

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_id = {executor.submit(_build, gid): gid for gid in game_ids}
            for future in as_completed(future_to_id):
                gid = future_to_id[future]
                try:
                    tables_by_game.append(future.result())
                except Exception as exc:
                    LOG.warning("Failed to build historical PBP analytics for game %s: %s", gid, exc)
                    failures.append((str(gid), exc))

        if strict and failures:
            raise BatchScrapeError(failures)
        return build_historical_nhl_pbp_analytics_tables(tables_by_game)

    def scrape_game_bundles(
        self,
        game_ids: Iterable[int | str],
        max_workers: int = 4,
        **kwargs: Any,
    ) -> list[GameBundle]:
        """Build bundles in parallel; pass ``strict=True`` to reject partial results."""
        return client_dataset.scrape_game_bundles(self, game_ids, max_workers=max_workers, **kwargs)

    def scrape_historical_dataset(
        self,
        game_ids: Iterable[int | str],
        table: str = "pbp",
        engine: str = "pandas",
        **kwargs: Any,
    ) -> pd.DataFrame | Any:
        """Build one historical table across many bundles."""
        return client_dataset.scrape_historical_dataset(self, game_ids, table=table, engine=engine, **kwargs)

    def scrape_training_dataset(
        self,
        game_ids: Iterable[int | str],
        *,
        feature_sets: list[str] | None = None,
        target: str = "is_goal_event",
        include_replay: bool = False,
        engine: str = "pandas",
        **kwargs: Any,
    ) -> TrainingDataset:
        """Build a manifest-backed training dataset from a set of games."""
        return client_dataset.scrape_training_dataset(
            self,
            game_ids,
            feature_sets=feature_sets,
            target=target,
            include_replay=include_replay,
            engine=engine,
            **kwargs,
        )

    # ========================================================================
    # NHL-only Methods
    # ========================================================================

    def _nhl_only(self, method_name: str):
        if self.league != 'nhl':
            raise NotImplementedError(f"{method_name}() is only available for NHL.")

    def get_game_data(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        use_rich: bool | None = None,
    ) -> dict:
        """Get raw NHL play-by-play JSON dict for a game.

        Parameters:
        - game_id: NHL game ID
        - add_goal_replay: Whether to fetch goal replay URLs (default False)

        Returns:
        - dict: Full API response with enriched play records
        """
        self._nhl_only("get_game_data")
        from .nhl.scrapers.games import getGameData
        return getGameData(game_id, addGoalReplayData=add_goal_replay, use_rich=use_rich)

    def scrape_plays(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame:
        """Get NHL play-by-play data from JSON API as a DataFrame.

        Parameters:
        - game_id: NHL game ID
        - add_goal_replay: Whether to fetch goal replay URLs (default False)

        Returns:
        - pd.DataFrame: Play-by-play records with snake_case columns and game metadata
        """
        self._nhl_only("scrape_plays")
        from .nhl.scrapers.games import scrapePlays
        df = scrapePlays(
            game_id,
            addGoalReplayData=add_goal_replay,
            output_format="pandas",
            use_rich=use_rich,
        )
        return self._normalize_public_dataframe(df, "scrape_plays", stamp=False)

    def standings_by_date(
        self,
        date: str | None = None,
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list:
        """Get NHL standings for a specific date.

        Parameters:
        - date: Date string in 'YYYY-MM-DD' format. Defaults to Jan 1 of the previous year.
        - raw: If True, return the unprocessed list of records instead of a DataFrame.

        Returns:
        - pd.DataFrame (or list if raw=True): Standings data
        """
        self._nhl_only("standings_by_date")
        if raw:
            from .nhl.scrapers.standings import getStandingsData
            return getStandingsData(date, use_rich=use_rich)
        from .nhl.scrapers.standings import scrapeStandings
        df = scrapeStandings(date=date, output_format="pandas", use_rich=use_rich)
        return self._normalize_public_dataframe(df, "standings_by_date")

    def team_stats(
        self,
        team: str,
        season: int | str | None = None,
        session: int | str = 2,
        goalies: bool = False,
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list:
        """Get NHL team/club statistics.

        Parameters:
        - team: Team abbreviation (e.g., 'MTL')
        - season: Season ID (e.g., 20242025). Defaults to current season.
        - session: 1=pre-season, 2=regular season, 3=playoffs (default 2)
        - goalies: If True, return goalie stats; otherwise skater stats
        - raw: If True, return the unprocessed list of records instead of a DataFrame.

        Returns:
        - pd.DataFrame (or list if raw=True): Player statistics for the team
        """
        self._nhl_only("team_stats")
        if season is None:
            season = self._resolve_season()
        if raw:
            from .nhl.scrapers.stats import getTeamStatsData
            return getTeamStatsData(team, season, session, goalies, use_rich=use_rich)
        from .nhl.scrapers.stats import scrapeTeamStats
        df = scrapeTeamStats(
            team,
            season,
            session,
            goalies,
            output_format="pandas",
            use_rich=use_rich,
        )
        return self._normalize_public_dataframe(df, "team_stats")

    def draft(
        self,
        year: int | str = 2024,
        round: int | str = "all",
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list:  # noqa: A002
        """Get NHL draft picks for a given year and round.

        Parameters:
        - year: Draft year (e.g., 2024)
        - round: Round number or 'all' for all rounds (default 'all')
        - raw: If True, return the unprocessed list of records instead of a DataFrame.

        Returns:
        - pd.DataFrame (or list if raw=True): Draft pick records
        """
        self._nhl_only("draft")
        if raw:
            from .nhl.scrapers.draft import getDraftData
            return getDraftData(year, round, use_rich=use_rich)
        from .nhl.scrapers.draft import scrapeDraftData
        df = scrapeDraftData(year, round, output_format="pandas", use_rich=use_rich)
        return self._normalize_public_dataframe(df, "draft", stamp=False)

    def draft_records(
        self,
        year: int | str = 2025,
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list:
        """Get NHL draft records from the NHL Records API.

        Parameters:
        - year: Draft year (e.g., 2025)
        - raw: If True, return the unprocessed list of records instead of a DataFrame.

        Returns:
        - pd.DataFrame (or list if raw=True): Draft records with detailed player and team info
        """
        self._nhl_only("draft_records")
        if raw:
            from .nhl.scrapers.draft import getRecordsDraftData
            return getRecordsDraftData(year, use_rich=use_rich)
        from .nhl.scrapers.draft import scrapeDraftRecords
        df = scrapeDraftRecords(year, output_format="pandas", use_rich=use_rich)
        return self._normalize_public_dataframe(df, "draft_records", stamp=False)

    def team_draft_history(
        self,
        franchise: int | str = 1,
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list:
        """Get NHL draft history for a specific franchise.

        Parameters:
        - franchise: Franchise ID (e.g., 1 for New Jersey Devils)
        - raw: If True, return the unprocessed list of records instead of a DataFrame.

        Returns:
        - pd.DataFrame (or list if raw=True): All draft picks for the franchise
        """
        self._nhl_only("team_draft_history")
        if raw:
            from .nhl.scrapers.draft import getRecordsTeamDraftHistoryData
            return getRecordsTeamDraftHistoryData(franchise, use_rich=use_rich)
        from .nhl.scrapers.draft import scrapeTeamDraftHistory
        df = scrapeTeamDraftHistory(franchise, output_format="pandas", use_rich=use_rich)
        return self._normalize_public_dataframe(df, "team_draft_history", stamp=False)

    def central_scouting_rankings(
        self,
        year: int | str,
        *,
        category: int | str = 1,
        raw: bool = False,
        use_rich: bool | None = None,
    ) -> pd.DataFrame | list[dict[str, Any]]:
        """Get NHL Central Scouting prospect rankings from the NHL draft API.

        Category can be one of:
        - `1` or `'north-american-skater'`
        - `2` or `'international-skater'`
        - `3` or `'north-american-goalie'`
        - `4` or `'international-goalie'`
        """
        self._nhl_only("central_scouting_rankings")
        if raw:
            from .nhl.scrapers.draft import getCentralScoutingRankingsData
            return getCentralScoutingRankingsData(
                year=year,
                category=category,
                use_rich=use_rich,
            )
        from .nhl.scrapers.draft import scrapeCentralScoutingRankings
        df = scrapeCentralScoutingRankings(
            year=year,
            category=category,
            output_format="pandas",
            use_rich=use_rich,
        )
        return self._normalize_public_dataframe(df, "central_scouting_rankings", stamp=False)

    def goal_replay(self, json_url: str) -> list[dict]:
        """Get NHL goal replay data from a PPT replay URL.

        Parameters:
        - json_url: The pptReplayUrl from a goal play record

        Returns:
        - list[dict]: Goal replay data
        """
        self._nhl_only("goal_replay")
        from .nhl.scrapers.games import getGoalReplayData
        if self.strict:
            return getGoalReplayData(json_url, strict=True)
        return getGoalReplayData(json_url)

    def goal_replay_df(
        self,
        json_url: str,
        game_id: int | str | None = None,
        roster: pd.DataFrame | list[dict] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """Get NHL goal replay data as an analysis-ready DataFrame.

        Parameters:
        - json_url: The pptReplayUrl from a goal play record
        - game_id: Optional NHL game ID. If omitted, the method attempts to
          infer it from the replay URL.
        - roster: Optional roster data to merge into tracking rows. If not
          provided and a game ID is available, rosterSpots are fetched from
          game data automatically.
        - kwargs: Passed through to tracking_dict_to_df()

        Returns:
        - pd.DataFrame: Goal replay tracking rows, optionally enriched with
          roster metadata such as player names and positions.
        """
        self._nhl_only("goal_replay_df")
        df = client_replay.goal_replay_df(self, json_url, game_id=game_id, roster=roster, **kwargs)
        return self._normalize_public_dataframe(df, "goal_replay_tracking", stamp=False)

    def goal_replay_with_pbp(
        self,
        json_url: str,
        game_id: int | str | None = None,
        pbp: pd.DataFrame | None = None,
        pbp_columns: list[str] | None = None,
        roster: pd.DataFrame | list[dict] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """Join replay tracking rows back to the play-by-play event table."""
        self._nhl_only("goal_replay_with_pbp")
        df = client_replay.goal_replay_with_pbp(
            self,
            json_url,
            game_id=game_id,
            pbp=pbp,
            pbp_columns=pbp_columns,
            roster=roster,
            **kwargs,
        )
        return self._normalize_public_dataframe(df, "goal_replay_tracking", stamp=False)

    def goal_replay_summary(
        self,
        json_url: str,
        game_id: int | str | None = None,
        roster: pd.DataFrame | list[dict] | None = None,
        tracking_df: pd.DataFrame | None = None,
        pbp: pd.DataFrame | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """Summarize a replay clip to one row per tracked entity."""
        self._nhl_only("goal_replay_summary")
        df = client_replay.goal_replay_summary(
            self,
            json_url,
            game_id=game_id,
            roster=roster,
            tracking_df=tracking_df,
            pbp=pbp,
            **kwargs,
        )
        return self._normalize_public_dataframe(df, "goal_replay_summary", stamp=False)

    def goal_replay_features(
        self,
        json_url: str,
        game_id: int | str | None = None,
        roster: pd.DataFrame | list[dict] | None = None,
        tracking_df: pd.DataFrame | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """Build a replay feature frame suitable for modeling workflows."""
        self._nhl_only("goal_replay_features")
        df = client_replay.goal_replay_features(
            self,
            json_url,
            game_id=game_id,
            roster=roster,
            tracking_df=tracking_df,
            **kwargs,
        )
        return self._normalize_public_dataframe(df, "goal_replay_features", stamp=False)

    def html_pbp(self, game_id: int | str, raw: bool = False, return_raw: bool = False) -> pd.DataFrame | dict | tuple:
        """Scrape and parse NHL HTML play-by-play report.

        Parameters:
        - game_id: NHL game ID
        - raw: If True, return the raw HTML response dict with keys
          'data' (HTML string), 'urls', 'game_id', 'scraped_on', 'source'.
        - return_raw: Legacy flag; if True return (DataFrame, parsed_dict) tuple.

        Returns:
        - pd.DataFrame, dict (if raw=True), or tuple (if return_raw=True)
        """
        self._nhl_only("html_pbp")
        if raw:
            from .nhl.html_pbp import scrapeHtmlPbp
            return scrapeHtmlPbp(game_id)
        from .nhl.game_pipeline import scrape_html_pbp
        result = scrape_html_pbp(game_id, return_raw=return_raw)
        if return_raw:
            df, meta = result
            return self._normalize_public_dataframe(df, "html_pbp", stamp=False), meta
        return self._normalize_public_dataframe(result, "html_pbp", stamp=False)

    async def html_pbp_async(
        self,
        game_id: int | str,
        return_raw: bool = False,
    ) -> pd.DataFrame | tuple[pd.DataFrame, dict]:
        """Async variant of html_pbp() for NHL HTML play-by-play.

        Parameters:
        - game_id: NHL game ID
        - return_raw: If True return (DataFrame, parsed_dict) tuple.

        Returns:
        - pd.DataFrame or tuple (if return_raw=True)
        """
        self._nhl_only("html_pbp_async")
        from .nhl.game_pipeline import scrape_html_pbp_async

        result = await scrape_html_pbp_async(int(game_id), return_raw=return_raw)
        if return_raw:
            df, meta = result
            return self._normalize_public_dataframe(df, "html_pbp", stamp=False), meta
        return self._normalize_public_dataframe(result, "html_pbp", stamp=False)

    def shifts(self, game_id: int | str, raw: bool = False) -> pd.DataFrame | dict:
        """Scrape NHL HTML shift reports for a game.

        Parameters:
        - game_id: NHL game ID
        - raw: If True, return the raw HTML response dict with keys
          'home' (HTML string), 'away' (HTML string), 'urls', 'game_id',
          'scraped_on', 'source'.

        Returns:
        - pd.DataFrame (or dict if raw=True): Shift data for all players
        """
        self._nhl_only("shifts")
        if raw:
            from .nhl.html_shifts import scrapeHTMLShifts
            return scrapeHTMLShifts(game_id)
        from .nhl.game_pipeline import scrape_shifts
        df = scrape_shifts(game_id)
        return self._normalize_public_dataframe(df, "shifts", stamp=False)

    async def shifts_async(self, game_id: int | str) -> pd.DataFrame:
        """Async variant of shifts() for NHL HTML shift reports."""
        self._nhl_only("shifts_async")
        from .nhl.game_pipeline import scrape_shifts_async
        df = await scrape_shifts_async(int(game_id))
        return self._normalize_public_dataframe(df, "shifts", stamp=False)

    def scrape_game(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        include_tuple: bool = False,
    ) -> pd.DataFrame | tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str, str]:
        """Full NHL game pipeline combining HTML PBP, HTML shifts, and JSON API data.

        Merges event data with on-ice player assignments, strength state,
        and zone start qualifiers.

        Parameters:
        - game_id: NHL game ID
        - add_goal_replay: Whether to fetch goal replay data (default False)
        - include_tuple: If True, return
          (pbp_df, shifts_df, rosters_df, home_team, away_team)

        Returns:
        - pd.DataFrame (or tuple if include_tuple=True): Fully enriched PBP data
        """
        self._nhl_only("scrape_game")
        from .nhl.game_pipeline import scrape_game as _scrape_game
        result = _scrape_game(game_id, add_goal_replay_data=add_goal_replay, include_tuple=include_tuple)
        if include_tuple:
            if hasattr(result, "data") and hasattr(result, "_fields"):
                return (
                    self._normalize_public_dataframe(result.data, "game_pbp", stamp=False),
                    self._normalize_public_dataframe(result.shifts, "shifts", stamp=False),
                    self._normalize_public_dataframe(result.rosters, "rosters", stamp=False),
                    result.homeTeam,
                    result.awayTeam,
                )
            df, meta = result
            return self._normalize_public_dataframe(df, "game_pbp", stamp=False), meta
        return self._normalize_public_dataframe(result, "game_pbp", stamp=False)

    async def scrape_game_async(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        include_rosters: bool = False,
        include_shifts: bool = False,
        include_seconds_matrix: bool = False,
        include_strengths: bool = False,
    ) -> pd.DataFrame | tuple:
        """Async variant of scrape_game() for the full NHL game pipeline."""
        self._nhl_only("scrape_game_async")
        from .nhl.game_pipeline import scrape_game_async as _scrape_game_async

        result = await _scrape_game_async(
            int(game_id),
            add_goal_replay_data=add_goal_replay,
            include_rosters=include_rosters,
            include_shifts=include_shifts,
            include_seconds_matrix=include_seconds_matrix,
            include_strengths=include_strengths,
        )
        if isinstance(result, tuple) and hasattr(result, "_fields"):
            schemas = {"data": "game_pbp", "shifts": "shifts", "rosters": "rosters"}
            normalized = [
                self._normalize_public_dataframe(value, schemas[name], stamp=False)
                if name in schemas else value
                for name, value in zip(result._fields, result, strict=True)
            ]
            return type(result)(*normalized)
        if isinstance(result, tuple):
            df, meta = result
            return self._normalize_public_dataframe(df, "game_pbp", stamp=False), meta
        return self._normalize_public_dataframe(result, "game_pbp", stamp=False)

    async def scrape_game_bundle_async(
        self,
        game_id: int | str,
        add_goal_replay: bool = False,
        include_replay_features: bool = False,
    ) -> GameBundle:
        """Async wrapper for building a stable game bundle."""
        return await client_dataset.scrape_game_bundle_async(
            self,
            game_id,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
        )

    async def scrape_game_bundles_async(
        self,
        game_ids: Iterable[int | str],
        add_goal_replay: bool = False,
        include_replay_features: bool = False,
        concurrency: int = 4,
    ) -> list[GameBundle]:
        """Async bulk wrapper for building multiple game bundles."""
        return await client_dataset.scrape_game_bundles_async(
            self,
            game_ids,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
            concurrency=concurrency,
        )

    async def scrape_historical_dataset_async(
        self,
        game_ids: Iterable[int | str],
        table: str = "pbp",
        engine: str = "pandas",
        add_goal_replay: bool = False,
        include_replay_features: bool = False,
        concurrency: int = 4,
    ) -> pd.DataFrame | Any:
        """Async historical dataset builder across many game bundles."""
        return await client_dataset.scrape_historical_dataset_async(
            self,
            game_ids,
            table=table,
            engine=engine,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
            concurrency=concurrency,
        )

    async def scrape_training_dataset_async(
        self,
        game_ids: Iterable[int | str],
        *,
        feature_sets: list[str] | None = None,
        target: str = "is_goal_event",
        include_replay: bool = False,
        engine: str = "pandas",
        add_goal_replay: bool = False,
        include_replay_features: bool = False,
        concurrency: int = 4,
    ) -> TrainingDataset:
        """Async builder for a manifest-backed training dataset from many games."""
        return await client_dataset.scrape_training_dataset_async(
            self,
            game_ids,
            feature_sets=feature_sets,
            target=target,
            include_replay=include_replay,
            engine=engine,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
            concurrency=concurrency,
        )

    # ========================================================================
    # NHL Analytics / Advanced Stats
    # ========================================================================

    def build_shifts_events(self, shifts: pd.DataFrame) -> pd.DataFrame:
        """Convert shift data into ON/OFF events for play-by-play analysis.

        Parameters:
        - shifts: DataFrame from shifts()

        Returns:
        - pd.DataFrame: Shift ON/OFF events
        """
        self._nhl_only("build_shifts_events")
        from .nhl.shift_events import build_shifts_events
        df = build_shifts_events(shifts)
        return self._normalize_public_dataframe(df, "shift_events", stamp=False)

    def build_on_ice_long(self, df: pd.DataFrame) -> pd.DataFrame:
        """Convert list-based on-ice columns into a tidy long format table.

        Parameters:
        - df: PBP DataFrame with list-based on-ice columns

        Returns:
        - pd.DataFrame: Long-format on-ice table (no numbered wide columns)
        """
        self._nhl_only("build_on_ice_long")
        from .nhl.on_ice import build_on_ice_long
        result = build_on_ice_long(df)
        return self._normalize_public_dataframe(result, "on_ice_long", stamp=False)

    def build_on_ice_wide(
        self,
        df: pd.DataFrame,
        max_skaters: int = 6,
        include_goalie: bool = True,
        drop_list_cols: bool = False,
    ) -> pd.DataFrame:
        """Expand on-ice player lists into named wide columns (skater_1..N, goalie).

        Parameters:
        - df: PBP DataFrame with list-based on-ice columns
        - max_skaters: Max number of skater columns per team (default 6)
        - include_goalie: Whether to include goalie columns (default True)
        - drop_list_cols: Whether to drop the original list columns (default False)

        Returns:
        - pd.DataFrame: PBP with expanded wide on-ice columns
        """
        self._nhl_only("build_on_ice_wide")
        from .nhl.on_ice import build_on_ice_wide
        result = build_on_ice_wide(df, max_skaters=max_skaters, include_goalie=include_goalie, drop_list_cols=drop_list_cols)
        return self._normalize_public_dataframe(result, "on_ice_wide", stamp=False)

    def seconds_matrix(self, df: pd.DataFrame, shifts: pd.DataFrame) -> pd.DataFrame:
        """Create boolean player-by-second on-ice matrix.

        Parameters:
        - df: PBP DataFrame from scrape_game()
        - shifts: Shifts DataFrame from shifts()

        Returns:
        - pd.DataFrame: Matrix where rows=players, columns=game seconds, values=on-ice boolean
        """
        self._nhl_only("seconds_matrix")
        from .nhl.legacy_metrics import seconds_matrix
        legacy_shifts = shifts.rename(
            columns={
                "player_id": "playerId",
                "position_code": "positionCode",
                "team_id": "teamId",
                "game_id": "gameId",
            }
        )
        result = seconds_matrix(df, legacy_shifts)
        normalized = self._normalize_public_dataframe(result.reset_index(), "seconds_matrix", stamp=False)
        index_names = [
            self._to_snake_case(str(name)) if name is not None else name
            for name in result.index.names
        ]
        matrix_df = normalized.set_index(index_names)
        matrix_df.index = matrix_df.index.rename(result.index.names)
        return matrix_df

    def strengths_by_second(self, matrix_df: pd.DataFrame) -> pd.DataFrame:
        """Get per-second strength state table from a player-by-second matrix.

        Parameters:
        - matrix_df: Output from seconds_matrix()

        Returns:
        - pd.DataFrame: Per-second strength counts and labels for home/away
        """
        self._nhl_only("strengths_by_second")
        from .nhl.legacy_metrics import strengths_by_second
        result = strengths_by_second(matrix_df)
        return self._normalize_public_dataframe(result, "strengths_by_second", stamp=False)

    def toi_by_strength_all(
        self,
        matrix_df: pd.DataFrame,
        strengths_df: pd.DataFrame,
        in_seconds: bool = False,
    ) -> pd.DataFrame:
        """Get total time-on-ice per player per strength state.

        Parameters:
        - matrix_df: Output from seconds_matrix()
        - strengths_df: Output from strengths_by_second()
        - in_seconds: Return TOI in seconds instead of minutes (default False)

        Returns:
        - pd.DataFrame: Per-player, per-strength TOI
        """
        self._nhl_only("toi_by_strength_all")
        from .nhl.legacy_metrics import toi_by_strength_all
        result = toi_by_strength_all(matrix_df, strengths_df, in_seconds=in_seconds)
        return self._normalize_public_dataframe(result, "toi_by_strength_all", stamp=False)

    def shared_toi_teammates(
        self,
        matrix_df: pd.DataFrame,
        strengths_df: pd.DataFrame,
        in_seconds: bool = False,
    ) -> pd.DataFrame:
        """Get pairwise teammate shared time-on-ice by strength state.

        Parameters:
        - matrix_df: Output from seconds_matrix()
        - strengths_df: Output from strengths_by_second()
        - in_seconds: Return TOI in seconds instead of minutes (default False)

        Returns:
        - pd.DataFrame: Pairwise teammate TOI by strength
        """
        self._nhl_only("shared_toi_teammates")
        from .nhl.legacy_metrics import shared_toi_teammates_by_strength
        result = shared_toi_teammates_by_strength(matrix_df, strengths_df, in_seconds=in_seconds)
        return self._normalize_public_dataframe(result, "shared_toi_teammates", stamp=False)

    def shared_toi_opponents(
        self,
        matrix_df: pd.DataFrame,
        strengths_df: pd.DataFrame,
        in_seconds: bool = False,
    ) -> pd.DataFrame:
        """Get cross-team opponent shared time-on-ice by strength state.

        Parameters:
        - matrix_df: Output from seconds_matrix()
        - strengths_df: Output from strengths_by_second()
        - in_seconds: Return TOI in seconds instead of minutes (default False)

        Returns:
        - pd.DataFrame: Pairwise opponent TOI by strength
        """
        self._nhl_only("shared_toi_opponents")
        from .nhl.legacy_metrics import shared_toi_opponents_by_strength
        result = shared_toi_opponents_by_strength(matrix_df, strengths_df, in_seconds=in_seconds)
        return self._normalize_public_dataframe(result, "shared_toi_opponents", stamp=False)

    def on_ice_stats(
        self,
        pbp: pd.DataFrame,
        include_goalies: bool = False,
        rates: bool = False,
    ) -> pd.DataFrame:
        """Compute per-player, per-strength on-ice stats (Corsi, Fenwick, TOI).

        Metrics: CF/CA, FF/FA, SF/SA, GF/GA, PF/PA.

        Parameters:
        - pbp: Play-by-play DataFrame from scrape_game()
        - include_goalies: Whether to include goalies in output (default False)
        - rates: Whether to add per-60 rate columns (default False)

        Returns:
        - pd.DataFrame: Per-player, per-strength on-ice stats
        """
        self._nhl_only("on_ice_stats")
        from .nhl.legacy_metrics import on_ice_stats_by_player_strength
        result = on_ice_stats_by_player_strength(pbp, include_goalies=include_goalies, rates=rates)
        return self._normalize_public_dataframe(result, "on_ice_stats", stamp=False)

    def combo_on_ice_stats(
        self,
        pbp: pd.DataFrame,
        focus_team: str,
        n_team: int = 2,
        m_opp: int = 0,
        min_toi: int = 15,
        include_goalies: bool = False,
        rates: bool = False,
    ) -> pd.DataFrame:
        """Compute on-ice stats for player combinations on a focus team.

        Parameters:
        - pbp: Play-by-play DataFrame from scrape_game()
        - focus_team: Team abbreviation to compute combos for
        - n_team: Size of player combinations on the focus team (default 2)
        - m_opp: Size of opponent player combinations to cross against (default 0)
        - min_toi: Minimum TOI in seconds to include a combo (default 15)
        - include_goalies: Whether to include goalies in combinations (default False)
        - rates: Whether to add per-60 rate columns (default False)

        Returns:
        - pd.DataFrame: Combination on-ice stats by strength
        """
        self._nhl_only("combo_on_ice_stats")
        from .nhl.legacy_metrics import combo_on_ice_stats as _combo_on_ice_stats
        result = _combo_on_ice_stats(
            pbp, focus_team=focus_team, n_team=n_team, m_opp=m_opp,
            min_TOI=min_toi, include_goalies=include_goalies, rates=rates,
        )
        return self._normalize_public_dataframe(result, "combo_on_ice_stats", stamp=False)

    def team_strength_aggregates(self, pbp: pd.DataFrame, rates: bool = False) -> pd.DataFrame:
        """Aggregate on-ice shot/goal stats by team and strength state.

        Parameters:
        - pbp: Play-by-play DataFrame from scrape_game()
        - rates: Whether to add per-60 rate columns (default False)

        Returns:
        - pd.DataFrame: Per-team, per-strength aggregated stats
        """
        self._nhl_only("team_strength_aggregates")
        from .nhl.legacy_metrics import team_strength_aggregates
        result = team_strength_aggregates(pbp, rates=rates)
        return self._normalize_public_dataframe(result, "team_strength_aggregates_public", stamp=False)

    # ========================================================================
    # Internal Methods
    # ========================================================================

    def _scan_gap_seasons(self) -> list[dict]:
        """Discover non-regular season IDs for QMJHL/WHL by probing ID gaps between regular seasons.

        These leagues never populate ``playoffSeasons`` or the combined ``seasons`` list in their
        bootstrap responses, so playoff/preseason IDs are invisible unless explicitly probed.
        We infer season type from when games are played (Mar–Jun → playoffs, Jul–Sep → pre-season).
        """
        import re

        regular = self._bootstrap.get('regularSeasons', [])
        regular_ids = sorted(int(s['id']) for s in regular)
        if len(regular_ids) < 2:
            return []

        # Only probe gaps between the most recent 3 regular seasons to limit API calls
        recent = regular_ids[-3:]
        gap_ids: list[int] = []
        for i in range(len(recent) - 1):
            gap_ids.extend(range(recent[i] + 1, recent[i + 1]))

        if not gap_ids:
            return []

        month_abbrs = {
            'Jan': 1, 'Feb': 2, 'Mar': 3, 'Apr': 4, 'May': 5, 'Jun': 6,
            'Jul': 7, 'Aug': 8, 'Sep': 9, 'Oct': 10, 'Nov': 11, 'Dec': 12,
        }

        def parse_month(date_str: str) -> int:
            for abbr, num in month_abbrs.items():
                if abbr in date_str:
                    return num
            return 0

        def make_name(sid: int, s_type: str) -> str:
            prev = next(
                (s for s in sorted(regular, key=lambda x: -int(x['id'])) if int(s['id']) < sid),
                None,
            )
            nxt = next(
                (s for s in sorted(regular, key=lambda x: int(x['id'])) if int(s['id']) > sid),
                None,
            )
            m_prev = re.search(r'(\d{4})\s*[-\u2013]\s*\d{2}', (prev or {}).get('name', ''))
            m_next = re.search(r'(\d{4})\s*[-\u2013]\s*\d{2}', (nxt or {}).get('name', ''))
            if s_type == 'playoff' and m_prev:
                return f'{int(m_prev.group(1)) + 1} Playoffs'
            if s_type == 'preseason' and m_next:
                yr = int(m_next.group(1))
                return f'{yr}-{str(yr + 1)[2:]} Pre-Season'
            return f'Season {sid}'

        discovered: list[dict] = []
        for sid in gap_ids:
            try:
                url = build_schedule_url(self.league, self.config, '0', sid)
                data = self._fetch(url, cache_ttl=CACHE_TTL['standings'])
                if not isinstance(data, list) or not data:
                    continue
                sections = data[0].get('sections', [])
                if not sections:
                    continue
                games = sections[0].get('data', [])
                if not games:
                    continue
                first_month = parse_month(games[0].get('row', {}).get('date_with_day', ''))
                if 3 <= first_month <= 6:
                    s_type = 'playoff'
                elif 7 <= first_month <= 9:
                    s_type = 'preseason'
                else:
                    s_type = 'other'
                discovered.append({
                    'id': str(sid),
                    'name': make_name(sid, s_type),
                    '_season_type': s_type,
                })
            except Exception as e:
                LOG.debug("Gap-season probe failed for %s season id %s: %s", self.league, sid, e)
                continue

        return discovered

    def _fetch(self, url: str, cache_ttl: int) -> dict:
        """Fetch data with caching and rate limiting."""
        if cache_ttl > 0:
            cached = self.cache.get(url)
            if cached is not None:
                return cached

        if self.limiter:
            self.limiter.wait()

        try:
            response = self.session.get(url, timeout=30)
        except requests.exceptions.RequestException as exc:
            raise APIError(
                f"{self.league.upper()} request failed for {url}: {exc}"
            ) from exc

        status_code = getattr(response, "status_code", None)
        if status_code == 429:
            retry_after = response.headers.get("Retry-After") if hasattr(response, "headers") else None
            try:
                retry_seconds = int(retry_after) if retry_after else None
            except (TypeError, ValueError):
                retry_seconds = None
            raise RateLimitError(
                f"{self.league.upper()} rate limit exceeded for {url}",
                retry_after=retry_seconds,
            )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as exc:
            response_obj = getattr(exc, "response", None) or response
            raise APIError(
                f"{self.league.upper()} HTTP error for {url}: {exc}",
                status_code=getattr(response_obj, "status_code", status_code),
                response_text=getattr(response_obj, "text", None),
            ) from exc

        try:
            if self.league == 'nhl':
                data = response.json()
            else:
                text = clean_jsonp(response.text)
                data = json.loads(text) if text else {}
        except (json.JSONDecodeError, ValueError) as exc:
            raise APIError(
                f"{self.league.upper()} failed to decode response from {url}: {exc}",
                status_code=status_code,
                response_text=getattr(response, "text", None),
            ) from exc

        if cache_ttl > 0:
            self.cache.set(url, data, cache_ttl)

        return data

    def _build_url(self, data_type: str, **kwargs) -> str:  # noqa: PLR0912
        """Build a URL for the given data_type. Used by url_for(), fetch_raw(), and raw_source().

        Supported data_type values (all leagues unless noted):
            pbp, stats, schedule, roster, standings, bootstrap/scorebar,
            player_profile, player_game_log (NHL),
            teams (NHL, source='calendar'|'franchise'|'records'),
            teams_by_season, seasons,
            html_pbp (NHL), shifts_home (NHL), shifts_away (NHL),
            standings_by_date (NHL, date='YYYY-MM-DD'),
            team_stats (NHL, team=, season=, session=),
            draft (NHL, year=, round=),
            central_scouting_rankings (NHL, year=, category=),
            draft_records (NHL, year=),
            team_draft_history (NHL, franchise=).
        """
        season = kwargs.get('season')
        if data_type in {'stats', 'schedule', 'roster', 'player_profile', 'teams_by_season',
                         'player_game_log', 'team_stats'} and season is None:
            season = self._resolve_season()
        match data_type:
            case 'pbp':
                return build_pbp_url(self.league, self.config, validate_game_id(kwargs['game_id']))
            case 'stats':
                return build_stats_url(
                    self.league, self.config, season,
                    kwargs.get('team', 'all'),
                    kwargs.get('position', 'skaters'),
                    **{k: v for k, v in kwargs.items() if k not in {'season', 'team', 'position'}},
                )
            case 'schedule':
                return build_schedule_url(
                    self.league, self.config, kwargs.get('team', 'all'), season,
                    **{k: v for k, v in kwargs.items() if k not in {'season', 'team'}},
                )
            case 'roster':
                return build_roster_url(self.league, self.config, kwargs['team'], season)
            case 'standings':
                if self.league != 'nhl':
                    season = self._resolve_season(season)
                filters = {k: v for k, v in kwargs.items() if k != 'season'}
                return build_standings_url(self.league, self.config, season, **filters)
            case 'bootstrap' | 'scorebar':
                return build_bootstrap_url(
                    self.config,
                    game_id=kwargs.get('game_id'),
                    season=kwargs.get('season', 'latest'),
                    page_name=kwargs.get('page_name', 'scorebar'),
                )
            case 'player_profile':
                if self.league == 'nhl':
                    return build_nhl_player_landing_url(kwargs['player_id'])
                return build_player_page_url(
                    self.config, kwargs['player_id'], season,
                    kwargs.get('stats_type', 'standard'),
                )
            case 'player_game_log':
                self._nhl_only('player_game_log')
                return build_nhl_player_game_log_url(
                    kwargs['player_id'],
                    season,
                    kwargs.get('game_type', 2),
                )
            # ----------------------------------------------------------------
            # NHL + non-NHL team / season discovery
            # ----------------------------------------------------------------
            case 'teams':
                self._nhl_only('teams')
                source = kwargs.get('source', 'calendar')
                if source == 'franchise':
                    return build_nhl_franchise_url()
                if source == 'records':
                    return build_nhl_records_franchise_url()
                if source == 'calendar':
                    return build_nhl_schedule_calendar_url()
                raise ValueError(f"Invalid source '{source}'. Must be one of: calendar, franchise, records")
            case 'teams_by_season':
                if self.league == 'nhl':
                    return self._nhl_teams_by_season_url(season)
                # Non-NHL: bootstrap carries team list for the season
                return build_bootstrap_url(
                    self.config,
                    game_id=None,
                    season=season,
                    page_name='scorebar',
                )
            case 'seasons':
                if self.league == 'nhl':
                    return build_nhl_seasons_url()
                return build_bootstrap_url(
                    self.config,
                    game_id=None,
                    season='latest',
                    page_name='scorebar',
                )
            # ----------------------------------------------------------------
            # NHL-only HTML reports
            # ----------------------------------------------------------------
            case 'html_pbp':
                self._nhl_only('html_pbp')
                return build_nhl_html_pbp_url(str(kwargs['game_id']))
            case 'shifts_home':
                self._nhl_only('shifts_home')
                return build_nhl_html_shifts_home_url(str(kwargs['game_id']))
            case 'shifts_away':
                self._nhl_only('shifts_away')
                return build_nhl_html_shifts_visitor_url(str(kwargs['game_id']))
            # ----------------------------------------------------------------
            # NHL-only JSON endpoints
            # ----------------------------------------------------------------
            case 'standings_by_date':
                self._nhl_only('standings_by_date')
                from datetime import datetime as _dt
                date = kwargs.get('date', _dt.now().strftime('%Y-%m-%d'))
                return build_nhl_standings_url(date)
            case 'team_stats':
                self._nhl_only('team_stats')
                return build_nhl_club_stats_url(
                    kwargs['team'],
                    season,
                    kwargs.get('session', 2),
                )
            case 'draft':
                self._nhl_only('draft')
                return build_nhl_draft_picks_url(
                    kwargs.get('year', 2024),
                    kwargs.get('round', 1),
                )
            case 'central_scouting_rankings':
                self._nhl_only('central_scouting_rankings')
                return build_nhl_draft_rankings_url(
                    kwargs.get('year', 2025),
                    kwargs.get('category', 1),
                )
            case 'draft_records':
                self._nhl_only('draft_records')
                return build_nhl_records_draft_url(kwargs.get('year', 2025))
            case 'team_draft_history':
                self._nhl_only('team_draft_history')
                return build_nhl_records_team_draft_history_url(kwargs.get('franchise', 1))
            case _:
                raise ValueError(
                    f"Unknown data_type '{data_type}'. "
                    "See _build_url docstring for supported values."
                )

    def raw_source(self, endpoint: str, **kwargs) -> dict:
        """Fetch the raw HTTP response for bronze-layer (source-of-truth) storage.

        Returns the unmodified wire payload from the source API, bypassing the
        cache and all parsing / transformation.  Store the result as-is in a
        bronze database; apply transformations in the silver layer later.

        Parameters:
        - endpoint: Any endpoint supported by _build_url — see its docstring for
          the full list: 'pbp', 'stats', 'schedule', 'roster', 'standings',
          'bootstrap', 'player_profile', 'player_game_log', 'teams',
          'teams_by_season', 'seasons', 'html_pbp', 'shifts' (returns home+away),
          'standings_by_date', 'team_stats', 'draft', 'central_scouting_rankings', 'draft_records',
          'team_draft_history'.  Pass 'shifts_home'/'shifts_away' to fetch a
          single HTML report instead of both.
        - **kwargs: Same keyword arguments as the corresponding data method.

        Returns:
        - dict with keys:
            url (str): Source URL (list[str] for 'shifts')
            raw_text (str): Unmodified wire body — JSON, JSONP, or HTML
            scraped_at (str): ISO-8601 UTC timestamp
            content_type (str): Content-Type response header
            status_code (int): HTTP status code
            league (str): League code
            endpoint (str): Endpoint name
          For 'shifts', returns a dict with 'home' and 'away' sub-records
          instead of a flat structure.

        Examples:
            # All leagues — PBP bronze record
            >>> rec = HockeyScraper('ahl').raw_source('pbp', game_id=1027781)
            >>> rec['raw_text']   # raw JSONP string, untouched

            # NHL JSON API
            >>> rec = HockeyScraper('nhl').raw_source('standings_by_date', date='2026-03-01')
            >>> rec = HockeyScraper('nhl').raw_source('draft', year=2024, round=1)
            >>> rec = HockeyScraper('nhl').raw_source('team_stats', team='MTL', season=20252026)

            # NHL HTML reports
            >>> rec = HockeyScraper('nhl').raw_source('html_pbp', game_id=2023020001)
            >>> shifts = HockeyScraper('nhl').raw_source('shifts', game_id=2023020001)
            >>> shifts['home']['raw_text']  # home HTML shift report
            >>> shifts['away']['raw_text']  # away HTML shift report
        """
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()

        # 'shifts' is a special case: two separate HTML pages (home + away)
        if endpoint == 'shifts':
            self._nhl_only('shifts')
            home_url = build_nhl_html_shifts_home_url(str(kwargs['game_id']))
            away_url = build_nhl_html_shifts_visitor_url(str(kwargs['game_id']))
            if self.limiter:
                self.limiter.wait()
            home_resp = self.session.get(home_url, timeout=30)
            home_resp.raise_for_status()
            if self.limiter:
                self.limiter.wait()
            away_resp = self.session.get(away_url, timeout=30)
            away_resp.raise_for_status()
            return {
                "home": {
                    "url": home_url,
                    "raw_text": home_resp.text,
                    "scraped_at": now,
                    "content_type": home_resp.headers.get("Content-Type", ""),
                    "status_code": home_resp.status_code,
                },
                "away": {
                    "url": away_url,
                    "raw_text": away_resp.text,
                    "scraped_at": now,
                    "content_type": away_resp.headers.get("Content-Type", ""),
                    "status_code": away_resp.status_code,
                },
                "league": self.league,
                "endpoint": endpoint,
                "game_id": kwargs.get('game_id'),
                "scraped_at": now,
            }

        url = self._build_url(endpoint, **kwargs)

        if self.limiter:
            self.limiter.wait()

        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()

        return {
            "url": url,
            "raw_text": resp.text,
            "scraped_at": now,
            "content_type": resp.headers.get("Content-Type", ""),
            "status_code": resp.status_code,
            "league": self.league,
            "endpoint": endpoint,
        }

    def _format_hockeytech_schedule(self, df: pd.DataFrame) -> pd.DataFrame:
        """Rename raw HockeyTech schedule columns to consistent names."""
        column_map = {
            "prop.home_team_city.teamLink": "homeId",
            "prop.visiting_team_city.teamLink": "awayId",
            "prop.game_summary.gameLink": "gameId_",
            "row.game_id": "gameId",
            "row.date_with_day": "date",
            "row.home_goal_count": "homeScore",
            "row.visiting_goal_count": "awayScore",
            "row.attendance": "attendance",
            "row.game_status": "gameStatus",
            "row.home_team_city": "homeCity",
            "row.visiting_team_city": "awayCity",
            "row.venue_name": "venue",
        }
        df = df.rename(columns=column_map)
        cols_to_drop = [col for col in df.columns if col.startswith('prop.') or col.startswith('row.')]
        df = df.drop(columns=cols_to_drop)
        # Some leagues (e.g. QMJHL) lack row.game_id — promote gameId_ fallback
        if 'gameId' not in df.columns and 'gameId_' in df.columns:
            df = df.rename(columns={'gameId_': 'gameId'})
        elif 'gameId_' in df.columns:
            df = df.drop(columns=['gameId_'])
        return df
