"""HTML play-by-play report helpers for NHL games."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from selectolax.lexbor import LexborHTMLParser

from scrapernhl.core.http import fetch_html, fetch_html_async
from scrapernhl.core.logging_config import get_logger
from scrapernhl.exceptions import InvalidGameError, ParsingError
from scrapernhl.urls import build_nhl_html_pbp_url

LOG = get_logger(__name__)


def scrapeHtmlPbp(game: str | int) -> dict[str, Any]:  # noqa: N802
    """Synchronously fetch the NHL HTML play-by-play report for one game."""
    game_id = str(game)
    url = build_nhl_html_pbp_url(game_id)
    try:
        game_html = fetch_html(url)
        if not game_html:
            raise InvalidGameError(f"No HTML play-by-play data found for game {game_id}")
        return {
            "data": game_html,
            "urls": {"home": url, "away": url},
            "game_id": game_id,
            "scraped_on": datetime.now(timezone.utc).isoformat(),
            "source": "NHL HTML Play-by-Play Reports",
        }
    except InvalidGameError:
        raise
    except Exception as exc:
        raise InvalidGameError(f"Error fetching HTML play-by-play data for game {game_id}: {exc}") from exc


async def scrapeHtmlPbp_async(game: str | int) -> dict[str, Any]:  # noqa: N802
    """Asynchronously fetch the NHL HTML play-by-play report for one game."""
    game_id = str(game)
    url = build_nhl_html_pbp_url(game_id)
    try:
        game_html = await fetch_html_async(url)
        if not game_html:
            raise InvalidGameError(f"No HTML play-by-play data found for game {game_id}")
        return {
            "data": game_html,
            "urls": {"home": url, "away": url},
            "game_id": game_id,
            "scraped_on": datetime.now(timezone.utc).isoformat(),
            "source": "NHL HTML Play-by-Play Reports",
        }
    except InvalidGameError:
        raise
    except Exception as exc:
        raise InvalidGameError(f"Error fetching HTML play-by-play data for game {game_id}: {exc}") from exc


def _parse_on_ice_players(on_ice_raw: list[str]) -> tuple[list[list[str]], list[list[str]]]:
    """Split raw on-ice strings into skater and goalie sweater numbers."""
    skater_lists: list[list[str]] = []
    goalie_lists: list[list[str]] = []

    for team_str in on_ice_raw:
        if not team_str.strip():
            continue
        players = re.findall(r"(\d+)([CLRDG])", team_str)
        skaters: list[str] = []
        goalies: list[str] = []
        for number, position in players:
            if position == "G":
                goalies.append(number)
            else:
                skaters.append(number)
        skater_lists.append(skaters)
        goalie_lists.append(goalies if goalies else [])

    return skater_lists, goalie_lists


def _clean_cell_data(cells: list[str]) -> list[str]:
    """Normalize one raw HTML PBP row to the six expected columns."""
    if not cells:
        return []

    cleaned_cells: list[str] = []
    for cell in cells[:6]:
        if cell:
            cleaned_cells.append(
                cell.replace("\xa0", " ").replace("\u00a0", " ").replace("\u2009", " ").strip()
            )
        else:
            cleaned_cells.append("")

    while len(cleaned_cells) < 6:
        cleaned_cells.append("")
    return cleaned_cells


def _empty_result() -> dict[str, Any]:
    return {
        "data": [],
        "columns": ["#", "Per", "Str", "Time:Elapsed Game", "Event", "Description"],
        "home_on_ice": [],
        "away_on_ice": [],
        "home_goalie": [],
        "away_goalie": [],
    }


def parse_html_pbp(html: str) -> dict[str, Any]:
    """Parse one NHL HTML play-by-play report into rows plus on-ice data."""
    if not html or not html.strip():
        raise ValueError("HTML content cannot be empty")

    try:
        parser = LexborHTMLParser(html)
        table = parser.css("tr.oddColor, tr.evenColor")
        if not table:
            LOG.warning("No play-by-play rows found in HTML")
            return _empty_result()

        data: list[list[str]] = []
        home_on_ice: list[list[str]] = []
        away_on_ice: list[list[str]] = []
        home_goalie: list[list[str]] = []
        away_goalie: list[list[str]] = []

        for row in table:
            cells = [td.text(strip=True) for td in row.css("td")]
            on_ice_raw = [
                el.text(strip=True)
                for el in row.css("td > table > tbody")
                if len(el.text(strip=True)) > 5
            ]
            skater_lists, goalie_lists = _parse_on_ice_players(on_ice_raw)

            if len(skater_lists) == 2 and len(goalie_lists) == 2:
                away_on_ice.append(skater_lists[0])
                home_on_ice.append(skater_lists[1])
                home_goalie.append(goalie_lists[1])
                away_goalie.append(goalie_lists[0])
            else:
                away_on_ice.append([])
                home_on_ice.append([])
                home_goalie.append([])
                away_goalie.append([])

            if cells and len(cells) > 0:
                cells_data = _clean_cell_data(cells)
                if cells_data:
                    data.append(cells_data)

        return {
            "data": data,
            "columns": ["#", "Per", "Str", "Time:Elapsed Game", "Event", "Description"],
            "home_on_ice": home_on_ice,
            "away_on_ice": away_on_ice,
            "home_goalie": home_goalie,
            "away_goalie": away_goalie,
        }
    except Exception as exc:
        raise ParsingError(f"Error parsing HTML play-by-play data: {exc}") from exc


def _split_time_range(value: str | None) -> pd.Series:
    """Split a compact time-range string like '12:3415:45' into two values."""
    if not isinstance(value, str):
        return pd.Series([None, None])
    match = re.match(r"(\d{1,2}:\d{2})(\d{1,2}:\d{2})", value)
    if match is None:
        return pd.Series([None, None])
    return pd.Series([match.group(1).zfill(5), match.group(2).zfill(5)])


def scrape_html_pbp(
    game_id: int,
    return_raw: bool = False,
    *,
    time_str_to_seconds: Any,
) -> pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]:
    """Return the parsed NHL HTML play-by-play dataframe for one game."""
    raw = scrapeHtmlPbp(game_id)
    parsed = parse_html_pbp(raw["data"])
    df = pd.DataFrame(data=parsed["data"], columns=parsed["columns"])
    df[["timeInPeriod", "timeRemaining"]] = df["Time:Elapsed Game"].apply(_split_time_range)
    df["timeInPeriodSec"] = df["timeInPeriod"].apply(time_str_to_seconds)
    df["timeRemainingSec"] = df["timeRemaining"].apply(time_str_to_seconds)
    for col in ["home_on_ice", "away_on_ice", "home_goalie", "away_goalie"]:
        df[col] = parsed[col]
    return (df, parsed) if return_raw else df


async def scrape_html_pbp_async(game_id: int, return_raw: bool = False, *, time_str_to_seconds: Any):
    """Async wrapper around `scrape_html_pbp()`."""
    return await asyncio.to_thread(scrape_html_pbp, game_id, return_raw, time_str_to_seconds=time_str_to_seconds)
