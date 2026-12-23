"""HTML roster report helpers for NHL games."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from scrapernhl.core.logging_config import get_logger

LOG = get_logger(__name__)


def parse_html_rosters(html: str, *, strict: bool = False) -> dict[str, Any]:
    """Parse NHL roster-report HTML into team rosters, officials, and game info."""
    if not html or not html.strip():
        raise ValueError("HTML content cannot be empty")

    try:
        parser = LexborHTMLParser(html)
        game_info = _parse_game_info(parser)
        roster_tables = _find_roster_tables(parser)
        if len(roster_tables) < 2:
            message = f"Expected two roster tables, found {len(roster_tables)}"
            if strict:
                raise ValueError(message)
            LOG.warning(message)
        home_roster = _parse_team_roster(parser, "home", roster_tables)
        away_roster = _parse_team_roster(parser, "away", roster_tables)
        officials = _parse_officials(parser)
        return {
            "home": home_roster,
            "away": away_roster,
            "officials": officials,
            "gameInfo": game_info,
        }
    except Exception as exc:
        raise ValueError(f"Failed to parse roster HTML: {exc}") from exc


def _parse_game_info(parser: LexborHTMLParser) -> dict[str, str]:
    """Extract game information from the roster report HTML."""
    try:
        game_info: dict[str, str] = {}
        game_table = parser.css_first("#GameInfo")
        if game_table:
            rows = game_table.css("tr")
            for row in rows:
                cells = row.css("td")
                if len(cells) >= 2:
                    label = cells[0].text(strip=True)
                    value = cells[1].text(strip=True)
                    if label and value:
                        game_info[label.lower().replace(" ", "_")] = value

        if not game_info:
            selectors = {
                "date": "#GameInfo > tbody > tr:nth-child(4) > td",
                "attendance_venue": "#GameInfo > tbody > tr:nth-child(5) > td",
                "start_end": "#GameInfo > tbody > tr:nth-child(6) > td",
            }
            for key, selector in selectors.items():
                element = parser.css_first(selector)
                if element:
                    game_info[key] = element.text(strip=True)

        if "date" in game_info:
            date_text = game_info["date"]
            try:
                parsed_date = datetime.strptime(date_text, "%A, %B %d, %Y")
                game_info["date"] = parsed_date.isoformat()
                game_info["date_raw"] = date_text
            except ValueError:
                game_info["date_raw"] = date_text
                LOG.warning("Could not parse date '%s'", date_text)

        if "attendance_venue" in game_info:
            attendance_venue_text = game_info["attendance_venue"]
            attendance_match = re.search(r"Attendance\s+([\d,]+)", attendance_venue_text, re.IGNORECASE)
            venue_match = re.search(r"at\s+(.+)$", attendance_venue_text, re.IGNORECASE)
            if attendance_match:
                game_info["attendance"] = attendance_match.group(1).replace(",", "")
            if venue_match:
                game_info["venue"] = venue_match.group(1).strip()
            del game_info["attendance_venue"]

        if "start_end" in game_info:
            start_end_text = game_info["start_end"]
            start_match = re.search(r"Start\s+([^;]+)", start_end_text, re.IGNORECASE)
            end_match = re.search(r"End\s+(.+)$", start_end_text, re.IGNORECASE)
            if start_match:
                _set_time_fields(game_info, "start", start_match.group(1).strip())
            if end_match:
                _set_time_fields(game_info, "end", end_match.group(1).strip())
            del game_info["start_end"]

        return game_info
    except Exception as exc:
        LOG.warning("Could not parse game info: %s", exc)
        return {}


def _set_time_fields(game_info: dict[str, str], prefix: str, time_text: str) -> None:
    """Parse a start/end time field in the roster report."""
    raw_key = f"{prefix}_time_raw"
    value_key = f"{prefix}_time"
    tz_key = f"{prefix}_timezone"
    game_info[raw_key] = time_text
    try:
        time_pattern = r"(\d{1,2}:\d{2})(?:\s*(AM|PM))?\s*([A-Z]{3,4})?"
        time_tz_match = re.search(time_pattern, time_text, re.IGNORECASE)
        if not time_tz_match:
            return
        time_str = time_tz_match.group(1)
        am_pm = time_tz_match.group(2)
        timezone = time_tz_match.group(3)
        if am_pm:
            parsed_time = datetime.strptime(f"{time_str} {am_pm}", "%I:%M %p")
        else:
            parsed_time = datetime.strptime(time_str, "%H:%M")
        if "date" in game_info and game_info["date"] != game_info.get("date_raw"):
            game_date = datetime.fromisoformat(game_info["date"])
            combined_datetime = game_date.replace(hour=parsed_time.hour, minute=parsed_time.minute)
            game_info[value_key] = combined_datetime.isoformat()
        else:
            game_info[value_key] = parsed_time.time().isoformat()
        if timezone:
            game_info[tz_key] = timezone
    except ValueError:
        game_info[value_key] = time_text
        LOG.warning("Could not parse %s time '%s'", prefix, time_text)


def _find_roster_tables(parser: LexborHTMLParser) -> list[Any]:
    tables = []
    for table in parser.css("table"):
        if len(table.css("table")) > 1:
            continue
        parent = table.parent
        in_scratches = False
        # Older Lexbor versions crash when accessing the document node's attributes.
        while parent and parent.tag != "#document":
            if parent.attributes.get("id") == "Scratches":
                in_scratches = True
                break
            parent = parent.parent
        if in_scratches:
            continue
        text = table.text(strip=True)
        if "#PosName" not in text and not ("Pos" in text and "Name" in text):
            continue
        for row in table.css("tr"):
            cells = row.css("td")
            if len(cells) == 3:
                number, position, name = (cell.text(strip=True) for cell in cells)
                if number.isdigit() and position in {"C", "L", "D", "G", "R"} and name:
                    tables.append(table)
                    break
    return tables


def _direct_cells(row: Any) -> list[Any]:
    cells = []
    node = row.child
    while node:
        if node.tag == "td":
            cells.append(node)
        node = node.next
    return cells


def _parse_team_roster(
    parser: LexborHTMLParser, team: str, qualifying_tables: list[Any] | None = None,
) -> dict[str, Any]:
    """Extract roster information for a specific team."""
    try:
        team_data: dict[str, Any] = {
            "roster": [],
            "scratches": [],
            "head_coach": "",
            "goalies": [],
            "skaters": [],
        }
        if qualifying_tables is None:
            qualifying_tables = _find_roster_tables(parser)

        roster_tables: list[Any] = []
        if team == "away" and len(qualifying_tables) >= 1:
            roster_tables = [qualifying_tables[0]]
        elif team == "home" and len(qualifying_tables) >= 2:
            roster_tables = [qualifying_tables[1]]

        if roster_tables:
            roster_table = roster_tables[0]
            for row in roster_table.css("tr"):
                cells = row.css("td")
                if len(cells) != 3:
                    continue
                number_text = cells[0].text(strip=True)
                position_text = cells[1].text(strip=True)
                name_text = cells[2].text(strip=True)
                if number_text == "#" or position_text == "Pos":
                    continue
                if number_text.isdigit() and position_text in {"C", "L", "D", "G", "R"} and name_text:
                    player_info = {"number": number_text, "position": position_text, "name": name_text}
                    if position_text == "G":
                        team_data["goalies"].append(player_info)
                    else:
                        team_data["skaters"].append(player_info)
                    team_data["roster"].append(player_info)

        scratch_table = parser.css_first("#Scratches")
        if scratch_table:
            scratch_columns = _direct_cells(scratch_table)
            if len(scratch_columns) >= 2:
                scratch_column = scratch_columns[1] if team == "home" else scratch_columns[0]
                scratch_player_table = scratch_column.css_first("table")
                if scratch_player_table:
                    for row in scratch_player_table.css("tr"):
                        cells = row.css("td")
                        if len(cells) != 3:
                            continue
                        number_text = cells[0].text(strip=True)
                        position_text = cells[1].text(strip=True)
                        name_text = cells[2].text(strip=True)
                        if number_text == "#" or position_text == "Pos":
                            continue
                        if number_text.isdigit() and position_text in {"C", "L", "D", "G", "R"} and name_text:
                            team_data["scratches"].append(
                                {"number": number_text, "position": position_text, "name": name_text}
                            )

        coaches_table = parser.css_first("#HeadCoaches")
        if coaches_table:
            coach_columns = _direct_cells(coaches_table)
            if len(coach_columns) >= 2:
                coach_column = coach_columns[1] if team == "home" else coach_columns[0]
                coach_text = coach_column.text(strip=True)
                if coach_text and len(coach_text) > 1:
                    team_data["head_coach"] = coach_text

        return team_data
    except Exception as exc:
        LOG.warning("Could not parse %s roster: %s", team, exc)
        return {"roster": [], "scratches": [], "head_coach": "", "goalies": [], "skaters": []}


def _parse_officials(parser: LexborHTMLParser) -> dict[str, list[str]]:
    """Extract officials information from the HTML."""
    try:
        officials: dict[str, list[str]] = {"referees": [], "linesmen": [], "standby": []}
        officials_table = parser.css_first("#Officials")
        if not officials_table:
            for row in parser.css("tr"):
                cells = _direct_cells(row)
                labels = [cell.text(strip=True).lower() for cell in cells]
                if len(labels) != 2 or "referee" not in labels[0] or not any(
                    label in labels[1] for label in ("linesman", "linesmen", "linesperson")
                ):
                    continue
                next_row = row.next
                while next_row and next_row.tag != "tr":
                    next_row = next_row.next
                if next_row:
                    for kind, cell in zip(("referees", "linesmen"), _direct_cells(next_row), strict=False):
                        for item in cell.css("tr"):
                            name = item.text(strip=True)
                            if name:
                                officials[kind].append(name)
                return officials
        if officials_table:
            current_type: str | None = None
            for row in officials_table.css("tr"):
                row_text = row.text(strip=True).lower()
                if "referee" in row_text:
                    current_type = "referees"
                elif "linesmen" in row_text or "linesman" in row_text:
                    current_type = "linesmen"
                elif "standby" in row_text:
                    current_type = "standby"
                elif current_type and row_text:
                    officials[current_type].append(row_text)
        return officials
    except Exception as exc:
        LOG.warning("Could not parse officials: %s", exc)
        return {"referees": [], "linesmen": [], "standby": []}
