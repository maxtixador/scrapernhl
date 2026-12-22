"""Roster report parsing regressions."""

import pytest

from scrapernhl.nhl.html_rosters import parse_html_rosters


def _player_table(number, position, name):
    return (
        "<table><tr><td>#</td><td>Pos</td><td>Name</td></tr>"
        f"<tr><td>{number}</td><td>{position}</td><td>{name}</td></tr></table>"
    )


def test_nested_roster_tables_and_direct_team_columns():
    away = _player_table(1, "G", "Away Goalie")
    home = _player_table(2, "C", "Home Skater")
    away_scratch = _player_table(3, "D", "Away Scratch")
    home_scratch = _player_table(4, "L", "Home Scratch")
    html = (
        "<table><tr><td><table><tr>"
        f"<td>{away}</td><td>{home}</td>"
        "</tr></table></td></tr>"
        f'<tr id="Scratches"><td>{away_scratch}</td><td>{home_scratch}</td></tr>'
        '<tr id="HeadCoaches"><td><table><tr><td>Away Coach</td></tr></table></td>'
        "<td><table><tr><td>Home Coach</td></tr></table></td></tr></table>"
    )

    result = parse_html_rosters(html, strict=True)

    assert [p["name"] for p in result["away"]["roster"]] == ["Away Goalie"]
    assert [p["name"] for p in result["home"]["roster"]] == ["Home Skater"]
    assert [p["name"] for p in result["away"]["scratches"]] == ["Away Scratch"]
    assert [p["name"] for p in result["home"]["scratches"]] == ["Home Scratch"]
    assert result["away"]["head_coach"] == "Away Coach"
    assert result["home"]["head_coach"] == "Home Coach"


def test_unrecognized_report_can_raise_or_warn(scrapernhl_caplog):
    html = "<html><body>Report unavailable</body></html>"
    result = parse_html_rosters(html)
    assert not result["home"]["roster"]
    assert "Expected two roster tables" in scrapernhl_caplog.text
    with pytest.raises(ValueError, match="Expected two roster tables"):
        parse_html_rosters(html, strict=True)


def test_officials_column_layout_without_id():
    html = (
        "<table><tr>"
        f"<td>{_player_table(1, 'G', 'Away')}</td>"
        f"<td>{_player_table(2, 'C', 'Home')}</td>"
        "</tr></table>"
        "<table><tr><td>Referee</td><td>Linesperson</td></tr><tr>"
        "<td><table><tr><td>#1 Ref One</td></tr><tr><td>#2 Ref Two</td></tr></table></td>"
        "<td><table><tr><td>#3 Line One</td></tr></table></td>"
        "</tr></table>"
    )
    officials = parse_html_rosters(html, strict=True)["officials"]
    assert officials["referees"] == ["#1 Ref One", "#2 Ref Two"]
    assert officials["linesmen"] == ["#3 Line One"]


def test_game_info_normalizes_date_attendance_and_times():
    html = (
        '<table id="GameInfo">'
        "<tr><td>Date</td><td>Tuesday, October 10, 2023</td></tr>"
        "<tr><td>Attendance Venue</td><td>Attendance 18,000 at Arena</td></tr>"
        "<tr><td>Start End</td><td>Start 7:00 PM EDT; End 9:30 PM EDT</td></tr>"
        "</table>"
        f"{_player_table(1, 'G', 'Away')}{_player_table(2, 'C', 'Home')}"
    )

    info = parse_html_rosters(html, strict=True)["gameInfo"]

    assert info["date"] == "2023-10-10T00:00:00"
    assert info["date_raw"] == "Tuesday, October 10, 2023"
    assert info["attendance"] == "18000"
    assert info["venue"] == "Arena"
    assert info["start_time"] == "2023-10-10T19:00:00"
    assert info["end_time"] == "2023-10-10T21:30:00"
    assert info["start_timezone"] == info["end_timezone"] == "EDT"
