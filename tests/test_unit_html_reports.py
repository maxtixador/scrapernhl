"""Focused contracts for NHL HTML report parsers."""

import pytest

from scrapernhl.nhl.html_pbp import parse_html_pbp
from scrapernhl.nhl.html_shifts import parse_html_shifts


def test_html_pbp_extracts_event_and_both_teams_on_ice():
    html = (
        "<table><tr class='oddColor'>"
        "<td>1</td><td>1</td><td>5x5</td><td>00:1020:00</td>"
        "<td>SHOT</td><td>Shot description</td>"
        "<td><table><tbody><tr><td>11C 30G</td></tr></tbody></table></td>"
        "<td><table><tbody><tr><td>22D 31G</td></tr></tbody></table></td>"
        "</tr></table>"
    )
    result = parse_html_pbp(html)
    assert result["data"] == [["1", "1", "5x5", "00:1020:00", "SHOT", "Shot description"]]
    assert result["away_on_ice"] == [["11"]]
    assert result["away_goalie"] == [["30"]]
    assert result["home_on_ice"] == [["22"]]
    assert result["home_goalie"] == [["31"]]


def test_html_pbp_rejects_empty_input():
    with pytest.raises(ValueError, match="cannot be empty"):
        parse_html_pbp(" ")


def test_html_shifts_extracts_player_and_duration_and_surfaces_empty_side():
    html = (
        "<html><body><div class='pageBreakAfter'><table><tbody>"
        "<tr></tr><tr></tr><tr><td><table><tr><td>HOME</td></tr></table></td></tr>"
        "<tr><td><table><tbody><tr><td class='playerHeading'>12 PLAYER</td></tr>"
        "</tbody></table></td></tr></tbody></table></div>"
        "<table><tr class='oddColor'><td>1</td><td>1</td><td>00:00 / 20:00</td>"
        "<td>00:45 / 19:15</td><td>00:45</td><td>SHOT</td></tr>"
        "<tr class='evenColor'><td>TOT</td></tr></table></body></html>"
    )
    result = parse_html_shifts(html, "")
    shift = result["home"]["shifts"][0]
    assert shift["player_name"] == "12 PLAYER"
    assert shift["jersey_number"] == 12
    assert shift["duration_seconds"] == 45
    assert shift["start_time_remaining"] == "20:00"
    assert result["parsing_metadata"]["total_shifts"] == 1
    assert result["away"]["metadata"]["parsing_error"] == "Empty HTML content"
