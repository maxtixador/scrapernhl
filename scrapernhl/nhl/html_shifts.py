"""HTML shifts report helpers for NHL games."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from scrapernhl.core.http import fetch_html, fetch_html_async
from scrapernhl.core.logging_config import get_logger
from scrapernhl.exceptions import APIError
from scrapernhl.urls import build_nhl_html_shifts_home_url, build_nhl_html_shifts_visitor_url

LOG = get_logger(__name__)


def scrapeHTMLShifts(game: str | int) -> dict[str, Any]:  # noqa: N802
    """Synchronously fetch the NHL HTML shifts reports for one game."""
    game_id = str(game)
    url_home = build_nhl_html_shifts_home_url(game_id)
    url_away = build_nhl_html_shifts_visitor_url(game_id)
    try:
        html_home = fetch_html(url_home)
        html_away = fetch_html(url_away)
        if not html_home and not html_away:
            raise ValueError(f"No HTML shifts data found for game {game_id}")
        return {
            "home": html_home,
            "away": html_away,
            "urls": {"home": url_home, "away": url_away},
            "game_id": game_id,
            "scraped_on": datetime.now(timezone.utc).isoformat(),
            "source": "NHL HTML Shifts Reports",
        }
    except Exception as exc:
        raise APIError(f"Error fetching HTML shifts data for game {game_id}: {exc}") from exc


async def scrapeHTMLShifts_async(game: str | int) -> dict[str, Any]:  # noqa: N802
    """Asynchronously fetch the NHL HTML shifts reports for one game."""
    game_id = str(game)
    url_home = build_nhl_html_shifts_home_url(game_id)
    url_away = build_nhl_html_shifts_visitor_url(game_id)
    try:
        html_home = await fetch_html_async(url_home)
        html_away = await fetch_html_async(url_away)
        if not html_home and not html_away:
            raise ValueError(f"No HTML shifts data found for game {game_id}")
        return {
            "home": html_home,
            "away": html_away,
            "urls": {"home": url_home, "away": url_away},
            "game_id": game_id,
            "scraped_on": datetime.now(timezone.utc).isoformat(),
            "source": "NHL HTML Shifts Reports",
        }
    except Exception as exc:
        raise APIError(f"Error fetching HTML shifts data for game {game_id}: {exc}") from exc


def parse_html_shifts(html_home: str, html_away: str) -> dict[str, Any]:
    """Parse both home and away NHL HTML shifts reports."""

    def _parse_team_shifts(html_content: str, team_type: str) -> dict[str, Any]:
        if not html_content or not html_content.strip():
            return {
                "shifts": [],
                "summary": [],
                "team_name": f"Unknown {team_type}",
                "metadata": {"parsing_error": "Empty HTML content"},
            }

        try:
            parser = LexborHTMLParser(html_content)
            team_name_selector = (
                "body > div.pageBreakAfter > table > tbody > tr:nth-child(3) "
                "> td > table > tbody > tr > td"
            )
            team_name_element = parser.css(team_name_selector)
            team_name = team_name_element[0].text(strip=True) if team_name_element else f"Unknown {team_type}"

            player_rows_selector = (
                "body > div.pageBreakAfter > table > tbody > tr:nth-child(4) "
                "> td > table > tbody > tr"
            )
            n_trs = len(parser.css(player_rows_selector))
            players: list[str] = []
            for i in range(n_trs):
                player_selector = (
                    f"body > div.pageBreakAfter > table > tbody > "
                    f"tr:nth-child(4) > td > table > tbody > "
                    f"tr:nth-child({i + 1}) > td.playerHeading"
                )
                player_element = parser.css(player_selector)
                if player_element:
                    players.append(player_element[0].text(strip=True))

            rows = parser.css("tr.oddColor, tr.evenColor")
            raw_data: list[list[str]] = []
            for row in rows:
                cells = [td.text(strip=True) for td in row.css("td")]
                if cells:
                    raw_data.append(cells)

            player_data_groups: list[list[list[str]]] = []
            current_group: list[list[str]] = []
            for shift_cells in raw_data:
                if shift_cells and shift_cells[0] == "TOT":
                    if current_group:
                        player_data_groups.append(current_group)
                    current_group = []
                else:
                    current_group.append(shift_cells)
            if current_group:
                player_data_groups.append(current_group)

            player_shifts_dict: dict[str, list[list[str]]] = dict(
                zip(players, player_data_groups, strict=False)
            )

            shift_columns = [
                "shift_number",
                "period",
                "start_time_elapsed_game",
                "end_time_elapsed_game",
                "duration",
                "event",
            ]
            summary_columns = [
                "period",
                "shifts_count",
                "average_duration",
                "total_ice_time",
                "even_strength_total",
                "power_play_total",
                "short_handed_total",
            ]

            all_shifts: list[dict[str, Any]] = []
            all_summary: list[dict[str, Any]] = []

            for player_name, shifts_data in player_shifts_dict.items():
                jersey_number = None
                if " " in player_name:
                    try:
                        jersey_number = int(player_name.split(" ")[0])
                    except (ValueError, IndexError):
                        jersey_number = None

                shift_records = [row for row in shifts_data if len(row) == 6]
                summary_records = [row for row in shifts_data if len(row) == 7]

                for shift_row in shift_records:
                    shift_record: dict[str, Any] = dict(zip(shift_columns, shift_row, strict=False))
                    shift_record["player_name"] = player_name
                    shift_record["jersey_number"] = jersey_number
                    shift_record["team_type"] = team_type
                    shift_record["team_name"] = team_name

                    if "/" in shift_record["start_time_elapsed_game"]:
                        start_parts = shift_record["start_time_elapsed_game"].split(" / ")
                        shift_record["start_time_in_period"] = start_parts[0] if len(start_parts) > 0 else ""
                        shift_record["start_time_remaining"] = start_parts[1] if len(start_parts) > 1 else ""
                    if "/" in shift_record["end_time_elapsed_game"]:
                        end_parts = shift_record["end_time_elapsed_game"].split(" / ")
                        shift_record["end_time_in_period"] = end_parts[0] if len(end_parts) > 0 else ""
                        shift_record["end_time_remaining"] = end_parts[1] if len(end_parts) > 1 else ""

                    if ":" in shift_record["duration"]:
                        try:
                            duration_parts = shift_record["duration"].split(":")
                            shift_record["duration_seconds"] = int(duration_parts[0]) * 60 + int(duration_parts[1])
                        except (ValueError, IndexError):
                            shift_record["duration_seconds"] = None

                    try:
                        shift_record["shift_number"] = int(shift_record["shift_number"])
                    except (ValueError, TypeError):
                        shift_record["shift_number"] = None

                    try:
                        period_value = shift_record["period"]
                        shift_record["period_number"] = 4 if period_value == "OT" else int(period_value)
                    except (ValueError, TypeError):
                        shift_record["period_number"] = None

                    all_shifts.append(shift_record)

                for summary_row in summary_records:
                    summary_record: dict[str, Any] = dict(zip(summary_columns, summary_row, strict=False))
                    summary_record["player_name"] = player_name
                    summary_record["jersey_number"] = jersey_number
                    summary_record["team_type"] = team_type
                    summary_record["team_name"] = team_name

                    for field in [
                        "average_duration",
                        "total_ice_time",
                        "even_strength_total",
                        "power_play_total",
                        "short_handed_total",
                    ]:
                        if field in summary_record and ":" in str(summary_record[field]):
                            try:
                                time_parts = str(summary_record[field]).split(":")
                                summary_record[f"{field}_seconds"] = int(time_parts[0]) * 60 + int(time_parts[1])
                            except (ValueError, IndexError):
                                summary_record[f"{field}_seconds"] = None

                    try:
                        period_value = summary_record["period"]
                        summary_record["period_number"] = 4 if period_value == "OT" else int(period_value)
                    except (ValueError, TypeError):
                        summary_record["period_number"] = None

                    try:
                        summary_record["shifts_count"] = int(summary_record["shifts_count"])
                    except (ValueError, TypeError):
                        summary_record["shifts_count"] = None

                    all_summary.append(summary_record)

            return {
                "shifts": all_shifts,
                "summary": all_summary,
                "team_name": team_name,
                "metadata": {
                    "players_count": len(players),
                    "total_shifts": len(all_shifts),
                    "total_summary_records": len(all_summary),
                    "parsing_successful": True,
                },
            }
        except Exception as exc:
            return {
                "shifts": [],
                "summary": [],
                "team_name": f"Unknown {team_type}",
                "metadata": {"parsing_error": str(exc), "parsing_successful": False},
            }

    home_data = _parse_team_shifts(html_home, "Home")
    away_data = _parse_team_shifts(html_away, "Away")
    return {
        "home": home_data,
        "away": away_data,
        "parsing_metadata": {
            "total_shifts": len(home_data["shifts"]) + len(away_data["shifts"]),
            "total_summary_records": len(home_data["summary"]) + len(away_data["summary"]),
            "home_parsing_successful": home_data["metadata"].get("parsing_successful", False),
            "away_parsing_successful": away_data["metadata"].get("parsing_successful", False),
            "parsed_on": datetime.now(timezone.utc).isoformat(),
        },
    }


async def parse_html_shifts_async(html_home: str, html_away: str) -> dict[str, Any]:
    """Async convenience wrapper for symmetry with other HTML helpers."""
    return await asyncio.to_thread(parse_html_shifts, html_home, html_away)
