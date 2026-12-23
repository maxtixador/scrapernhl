"""Canonical NHL game-pipeline helpers.

This module owns the HTML/API merge workflow that was historically embedded in
the legacy NHL monolith. The compatibility layer now re-exports these
functions while newer code can import from this module directly.
"""

from __future__ import annotations

import asyncio
from collections import namedtuple
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, cast

import numpy as np
import pandas as pd

from scrapernhl.core.logging_config import get_logger
from scrapernhl.core.utils import add_on_event_shift_start_qualifiers
from scrapernhl.nhl.html_pbp import _split_time_range, parse_html_pbp, scrapeHtmlPbp
from scrapernhl.nhl.html_shifts import parse_html_shifts, scrapeHTMLShifts, scrapeHTMLShifts_async
from scrapernhl.nhl.legacy_metrics import seconds_matrix
from scrapernhl.nhl.scrapers.games import getGameData
from scrapernhl.nhl.shift_events import (
    add_strengths_to_shifts_events,
    build_shifts_events,
    build_strength_segments_from_shifts,
    strengths_by_second_from_segments,
)
from scrapernhl.nhl.stages import (
    align_html_and_api_pbp,
    apply_on_ice_mappings,
    apply_player_assignments,
    apply_strength_and_zone_stages,
    expand_on_ice_player_columns,
    finalize_game_data,
)
from scrapernhl.nhl.utils import EVENT_MAPPING, _dedup_cols, _group_merge_index

LOG = get_logger(__name__)


def _time_str_to_seconds(time_str: str | None) -> int | None:
    """Convert a time string in ``MM:SS`` format to elapsed seconds."""
    if not time_str or not isinstance(time_str, str):
        return None
    try:
        minutes, seconds = time_str.split(":")
        return int(minutes) * 60 + int(seconds)
    except Exception:
        return None

def _build_sweater_number_lookup(roster: pd.DataFrame, key: str) -> dict[str, Any]:
    if roster.empty or "sweaterNumber" not in roster.columns or key not in roster.columns:
        return {}
    lookup = pd.Series(roster[key].to_numpy(), index=roster["sweaterNumber"].astype(str), copy=False)
    return cast(dict[str, Any], lookup.to_dict())


def _map_numbers_with_lookup(list_of_lists: list[Any], lookup: Mapping[str, Any]) -> list[list[Any]]:
    if not isinstance(list_of_lists, list) or not lookup:
        return list_of_lists
    out: list[list[Any]] = []
    for sub in list_of_lists:
        if isinstance(sub, list):
            out.append([lookup.get(str(x), x) for x in sub])
        else:
            out.append([sub])
    return out


def _map_numbers(list_of_lists: list[Any], roster: pd.DataFrame, key: str) -> list[list[Any]]:
    if not isinstance(list_of_lists, list) or roster.empty:
        return list_of_lists
    if "sweaterNumber" not in roster.columns or key not in roster.columns:
        return list_of_lists
    lookup = _build_sweater_number_lookup(roster, key)
    return _map_numbers_with_lookup(list_of_lists, lookup)


def _build_shifts_dataframe(parsed: Mapping[str, Any], api: Mapping[str, Any], game_id: int) -> pd.DataFrame:
    home_abbrev = api.get("homeTeam", {}).get("abbrev", "")
    away_abbrev = api.get("awayTeam", {}).get("abbrev", "")

    rosters = pd.json_normalize(api.get("rosterSpots", []), sep=".")
    home_shifts = pd.json_normalize(parsed["home"]["shifts"])
    away_shifts = pd.json_normalize(parsed["away"]["shifts"])
    shifts = pd.concat([home_shifts, away_shifts], ignore_index=True)
    shifts["period"] = shifts["period_number"].where(
        shifts["period_number"].notna(), shifts["period"]
    )
    home_id = api.get("homeTeam", {}).get("id")
    rosters["isHome"] = (rosters["teamId"] == home_id).astype(int)
    rosters["fullName"] = rosters["firstName.default"] + " " + rosters["lastName.default"]
    shifts["isHome"] = (shifts["team_type"] == "Home").astype(int)
    shifts = shifts.merge(
        rosters, left_on=["jersey_number", "isHome"], right_on=["sweaterNumber", "isHome"], how="left"
    )

    for col in ["start_time_in_period", "start_time_remaining", "end_time_in_period", "end_time_remaining"]:
        shifts[f"{col}_seconds"] = shifts[col].apply(
            lambda x: _time_str_to_seconds(x) if isinstance(x, str) else x
        )

    if api["gameType"] not in (3, "3"):
        shifts["elapsed_time_start"] = np.where(
            shifts["period_number"] != 5,
            shifts["start_time_in_period_seconds"] + (shifts["period_number"] - 1) * 20 * 60,
            np.nan,
        )
        shifts["elapsed_time_end"] = np.where(
            shifts["period_number"] != 5,
            shifts["end_time_in_period_seconds"] + (shifts["period_number"] - 1) * 20 * 60,
            np.nan,
        )
    else:
        shifts["elapsed_time_start"] = shifts["start_time_in_period_seconds"] + (shifts["period_number"] - 1) * 20 * 60
        shifts["elapsed_time_end"] = shifts["end_time_in_period_seconds"] + (shifts["period_number"] - 1) * 20 * 60

    shifts["gameId"] = game_id
    shifts["homeTeam"] = home_abbrev
    shifts["awayTeam"] = away_abbrev
    return shifts


def _fetch_parsed_shifts_report(game_id: int) -> dict[str, Any]:
    html = scrapeHTMLShifts(game_id)
    return parse_html_shifts(html["home"], html["away"])


async def _fetch_parsed_shifts_report_async(game_id: int) -> dict[str, Any]:
    html = await scrapeHTMLShifts_async(game_id)
    return await asyncio.to_thread(parse_html_shifts, html["home"], html["away"])


def _fetch_scrape_game_sources(
    game_id: int | str,
    add_goal_replay_data: bool = False,
) -> tuple[tuple[pd.DataFrame, Mapping[str, Any]], dict[str, Any], dict[str, Any]]:
    from .scrapers.games import getGameData

    game_id_int = int(game_id)
    with ThreadPoolExecutor(max_workers=3) as executor:
        html_future = executor.submit(scrape_html_pbp, game_id_int, True)
        api_future = executor.submit(getGameData, game_id, add_goal_replay_data)
        shifts_future = executor.submit(_fetch_parsed_shifts_report, game_id_int)
        return html_future.result(), api_future.result(), shifts_future.result()


async def _fetch_scrape_game_sources_async(
    game_id: int | str,
    add_goal_replay_data: bool = False,
) -> tuple[tuple[pd.DataFrame, Mapping[str, Any]], dict[str, Any], dict[str, Any]]:
    from .scrapers.games import getGameData

    game_id_int = int(game_id)
    html_result, api, parsed_shifts = await asyncio.gather(
        scrape_html_pbp_async(game_id_int, return_raw=True),
        asyncio.to_thread(getGameData, game_id, add_goal_replay_data),
        _fetch_parsed_shifts_report_async(game_id_int),
    )
    return html_result, api, parsed_shifts


def scrape_html_pbp(game_id: int, return_raw: bool = False) -> pd.DataFrame | tuple[pd.DataFrame, Mapping[str, Any]]:
    raw = scrapeHtmlPbp(game_id)
    parsed = parse_html_pbp(raw["data"])
    df = pd.DataFrame(data=parsed["data"], columns=parsed["columns"])
    df[["timeInPeriod", "timeRemaining"]] = df["Time:Elapsed Game"].apply(_split_time_range)
    df["timeInPeriodSec"] = df["timeInPeriod"].apply(_time_str_to_seconds)
    df["timeRemainingSec"] = df["timeRemaining"].apply(_time_str_to_seconds)
    for col in ["home_on_ice", "away_on_ice", "home_goalie", "away_goalie"]:
        df[col] = parsed[col]
    return (df, parsed) if return_raw else df


async def scrape_html_pbp_async(game_id: int, return_raw: bool = False):
    """Async wrapper around scrape_html_pbp using a background thread."""
    return await asyncio.to_thread(scrape_html_pbp, game_id, return_raw)


def scrape_shifts(game_id: int) -> pd.DataFrame:
    parsed = _fetch_parsed_shifts_report(game_id)
    api = getGameData(game_id)
    return _build_shifts_dataframe(parsed, api, game_id)


async def scrape_shifts_async(game_id: int) -> pd.DataFrame:
    parsed, api = await asyncio.gather(
        _fetch_parsed_shifts_report_async(game_id),
        asyncio.to_thread(getGameData, game_id),
    )
    return _build_shifts_dataframe(parsed, api, game_id)


def _build_game_dataframe(
    df_html: pd.DataFrame,
    html_meta: Mapping[str, Any],
    api: dict[str, Any],
    parsed_shifts: Any,
    game_id: int | str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str, str, pd.DataFrame]:
    meta_vals = {
        "gameId": api.get("id"),
        "venue": (api.get("venue") or {}).get("default"),
        "venueLocation": (api.get("venueLocation") or {}).get("default"),
        "gameDate": api.get("gameDate"),
        "gameType": api.get("gameType"),
        "startTimeUTC": api.get("startTimeUTC"),
        "easternUTCOffset": api.get("easternUTCOffset"),
        "venueUTCOffset": api.get("venueUTCOffset"),
        "scrapedOn": datetime.now(timezone.utc).isoformat(),
        "source": "NHL Play-by-Play API",
    }

    pbp = pd.json_normalize(api.get("plays", []), sep=".")
    pbp.columns = _dedup_cols(pbp.columns)
    rosters = pd.json_normalize(api.get("rosterSpots", []), sep=".")
    home_id = api.get("homeTeam", {}).get("id")
    home_abbrev = api.get("homeTeam", {}).get("abbrev")
    away_abbrev = api.get("awayTeam", {}).get("abbrev")
    rosters["isHome"] = (rosters["teamId"] == home_id).astype(int)
    rosters["fullName"] = rosters["firstName.default"] + " " + rosters["lastName.default"]

    shifts = _build_shifts_dataframe(parsed_shifts, api, int(game_id))
    shifts_events = build_shifts_events(shifts)

    pbp.columns = (
        pbp.columns
        .str.replace(r"^details\.", "", regex=True)
        .str.replace(r"^periodDescriptor\.", "", regex=True)
    )
    pbp = pbp.rename(columns={"number": "period", "typeDescKey": "api_event"})

    if "eventOwnerTeamId" not in pbp.columns:
        pbp["eventOwnerTeamId"] = pd.NA

    pbp["isHome"] = (pbp["eventOwnerTeamId"] == home_id).astype(int)
    pbp["eventTeam"] = pbp["isHome"].map({1: home_abbrev, 0: away_abbrev})
    pbp["html_event"] = pbp["api_event"].map(EVENT_MAPPING)
    pbp["Event"] = pbp["html_event"]

    for col in ["Event", "Per", "Time"]:
        df_html[col] = df_html[col].astype(str)
    pbp["html_event"] = pbp["html_event"].astype(str)
    pbp["period"] = pbp["period"].astype(str)
    pbp["timeInPeriod"] = pbp["timeInPeriod"].astype(str)

    for col in ["awaySOG", "homeSOG", "homeScore", "awayScore"]:
        if col not in pbp.columns:
            pbp[col] = pd.NA
        pbp[col] = pbp[col].ffill().fillna(0).astype(int)

    df = align_html_and_api_pbp(df_html, pbp, _group_merge_index, _dedup_cols)
    df = apply_on_ice_mappings(
        df,
        rosters,
        dict(html_meta),
        _build_sweater_number_lookup,
        _map_numbers_with_lookup,
    )
    df = expand_on_ice_player_columns(df)

    df["Per"] = pd.to_numeric(df["Per"], errors="coerce").astype("Int16")
    df["timeInPeriodSec"] = pd.to_numeric(df["timeInPeriodSec"], errors="coerce").astype("Int16")

    tip = df["timeInPeriodSec"].astype("Int64")
    per = df["Per"].astype("Int64")
    is_playoff = api.get("gameType") in (3, "3")
    mask_reg_ot = (per.ne(5) | is_playoff) & tip.notna() & per.notna()
    df.loc[mask_reg_ot, "elapsedTime"] = tip[mask_reg_ot] + (per[mask_reg_ot] - 1) * 1200

    df = apply_player_assignments(df, rosters)
    df, shifts_events, strengths_df = apply_strength_and_zone_stages(
        df,
        shifts,
        shifts_events,
        game_id,
        build_strength_segments_from_shifts,
        strengths_by_second_from_segments,
        add_strengths_to_shifts_events,
        add_on_event_shift_start_qualifiers,
        _dedup_cols,
    )
    data = finalize_game_data(
        df,
        shifts_events,
        shifts,
        home_abbrev,
        away_abbrev,
        _dedup_cols,
        meta_vals=meta_vals,
    )

    dups = data.columns[data.columns.duplicated()].tolist()
    if dups:
        LOG.warning("Duplicate columns detected: %s", dups)
    data.columns = _dedup_cols(data.columns)
    return data, shifts, rosters, home_abbrev, away_abbrev, strengths_df


def _scrape_game_components(
    game_id: int | str,
    add_goal_replay_data: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str, str, pd.DataFrame, dict[str, Any]]:
    (df_html, html_meta), api, parsed_shifts = _fetch_scrape_game_sources(game_id, add_goal_replay_data)
    if "Time" not in df_html.columns and "timeInPeriod" in df_html.columns:
        df_html = df_html.rename(columns={"timeInPeriod": "Time"})
    required_html = {"Event", "Per", "Time"}
    missing = required_html - set(df_html.columns)
    if missing:
        raise KeyError(f"HTML PBP missing required columns: {missing}")

    data, shifts, rosters, home_abbrev, away_abbrev, _strengths_df = _build_game_dataframe(
        df_html, html_meta, api, parsed_shifts, game_id
    )
    return data, shifts, rosters, home_abbrev, away_abbrev, _strengths_df, api


def scrape_game(
    game_id: int | str,
    add_goal_replay_data: bool = False,
    include_tuple: bool = False,
) -> pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]:
    data, shifts, rosters, home_abbrev, away_abbrev, _strengths_df, _api = _scrape_game_components(
        game_id, add_goal_replay_data
    )

    if include_tuple:
        GameResult = namedtuple("GameResult", ["data", "shifts", "rosters", "homeTeam", "awayTeam"])
        return GameResult(data, shifts, rosters, home_abbrev, away_abbrev)
    return data


async def scrape_game_async(
    game_id: int | str,
    add_goal_replay_data: bool = False,
    include_rosters: bool = False,
    include_shifts: bool = False,
    include_seconds_matrix: bool = False,
    include_strengths: bool = False,
) -> pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]:
    (df_html, html_meta), api, parsed_shifts = await _fetch_scrape_game_sources_async(game_id, add_goal_replay_data)
    if "Time" not in df_html.columns and "timeInPeriod" in df_html.columns:
        df_html = df_html.rename(columns={"timeInPeriod": "Time"})
    required_html = {"Event", "Per", "Time"}
    missing = required_html - set(df_html.columns)
    if missing:
        raise KeyError(f"HTML PBP missing required columns: {missing}")

    data, shifts, rosters, _home_abbrev, _away_abbrev, strengths_df = _build_game_dataframe(
        df_html, html_meta, api, parsed_shifts, game_id
    )

    fields = ["data"]
    values: list[Any] = [data]
    if include_shifts:
        fields.append("shifts")
        values.append(shifts)
    if include_rosters:
        fields.append("rosters")
        values.append(rosters)
    if include_seconds_matrix:
        fields.append("matrix")
        values.append(seconds_matrix(data, shifts))
    if include_strengths:
        fields.append("strengths")
        values.append(strengths_df)

    if len(fields) == 1:
        return data
    GameResult = namedtuple("GameResult", ["data", *fields[1:]])  # type: ignore[misc]
    return GameResult(*values)
