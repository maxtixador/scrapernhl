"""Tests confirming bugs exist (expected to FAIL before fixes are applied).

Run with: .venv/bin/python -m pytest tests/test_bug_fixes.py -v
After all bugs are fixed, this file serves as a regression suite.
"""
import json
import logging
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from scrapernhl.client import HockeyScraper
from scrapernhl.enrichment import enrich_schedule, enrich_stats

# ---------------------------------------------------------------------------
# Helpers (mirrors test_unit_client.py)
# ---------------------------------------------------------------------------

def _make_scraper(league: str = "nhl", bootstrap: dict | None = None) -> HockeyScraper:
    scraper = HockeyScraper(league)
    scraper.session = MagicMock()
    scraper.cache = MagicMock()
    scraper.cache.get.return_value = None
    if bootstrap is not None:
        scraper.bootstrap_data = bootstrap
    return scraper


def _ok_response(body, *, jsonp: bool = False) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = 200
    if jsonp:
        resp.text = f"callback({json.dumps(body)})"
    else:
        text = json.dumps(body)
        resp.text = text
        resp.json.return_value = body
    resp.raise_for_status.return_value = None
    return resp


# ===========================================================================
# Bug 4 — tab character in attendance column map
# ===========================================================================

class TestAttendanceColumnTab:
    """_format_hockeytech_schedule has "row.attendance\\t" (with tab) in its
    rename map, so the real column "row.attendance" is never matched and
    attendance is silently dropped from every schedule DataFrame."""

    def _make_raw_schedule_df(self):
        """Simulate what pd.json_normalize produces from parse_schedule output."""
        return pd.DataFrame([{
            "row.game_id": "1001",
            "row.date_with_day": "Mon Jan 20",
            "row.home_goal_count": "3",
            "row.visiting_goal_count": "1",
            "row.attendance": "8500",   # no tab — this is the real column name
            "row.game_status": "Final",
            "row.home_team_city": "Toronto",
            "row.visiting_team_city": "Rouyn-Noranda",
            "row.venue_name": "Scotiabank Arena",
            "prop.home_team_city.teamLink": "54",
            "prop.visiting_team_city.teamLink": "62",
            "prop.game_summary.gameLink": "1001",
        }])

    def test_attendance_column_present_after_format(self):
        """After formatting, 'attendance' column must exist — currently fails due to tab."""
        scraper = _make_scraper("ohl", bootstrap={})
        df = self._make_raw_schedule_df()
        result = scraper._format_hockeytech_schedule(df)
        assert "attendance" in result.columns, (
            "attendance column was dropped — likely caused by tab char in column map key"
        )

    def test_attendance_value_preserved(self):
        scraper = _make_scraper("ohl", bootstrap={})
        df = self._make_raw_schedule_df()
        result = scraper._format_hockeytech_schedule(df)
        assert result["attendance"].iloc[0] == "8500"


class TestPublicDataFrameCleanup:
    def test_hockeytech_plus_minus_keeps_public_name(self):
        raw = pd.DataFrame(
            [
                {
                    "player_id": "1",
                    "name": "Lovelace, Ada",
                    "team_code": "BAT",
                    "plus_minus": "12",
                }
            ]
        )
        bootstrap = {
            "teamsNoAll": [{"id": "2", "team_code": "BAT", "logo": "logo.png"}],
            "regularSeasons": [{"id": "211", "name": "2025-26"}],
        }

        enriched = enrich_stats(raw, "qmjhl", bootstrap, season=211)
        result = _make_scraper("qmjhl", bootstrap={"qmjhl": bootstrap})._normalize_public_dataframe(
            enriched,
            "player_stats",
        )

        assert "plus_minus" in result.columns
        assert not any(column.startswith("unnamed") for column in result.columns)
        assert result["plus_minus"].iloc[0] == 12

    def test_schedule_uses_city_name_when_team_missing_from_bootstrap(self):
        raw = pd.DataFrame(
            [
                {
                    "gameId": "32269",
                    "date": "Fri, Jan 16",
                    "homeId": "52",
                    "awayId": "12",
                    "homeCity": "Ottawa - OHL",
                    "awayCity": "Gatineau",
                }
            ]
        )
        bootstrap = {
            "teamsNoAll": [{"id": "12", "name": "Gatineau, Olympiques", "team_code": "Gat"}],
            "regularSeasons": [{"id": "211", "name": "2025-26 | Regular Season"}],
        }

        enriched = enrich_schedule(raw, bootstrap, season=211, league="qmjhl")
        result = _make_scraper("qmjhl", bootstrap={"qmjhl": bootstrap})._normalize_public_dataframe(
            enriched,
            "schedule",
        )

        assert result["home_team"].iloc[0] == "Ottawa - OHL"
        assert result["away_team"].iloc[0] == "Gatineau, Olympiques"

    def test_teams_by_season_exposes_canonical_team_aliases(self):
        scraper = _make_scraper(
            "qmjhl",
            bootstrap={
                "qmjhl": {
                    "teamsNoAll": [{"id": "2", "name": "Acadie-Bathurst, Titan", "team_code": "Bat"}],
                    "regularSeasons": [{"id": "211", "name": "2025-26"}],
                }
            },
        )

        with patch.object(scraper, "_get_season_bootstrap", return_value=scraper._bootstrap):
            result = scraper.teams_by_season(season=211)

        assert result["team_id"].iloc[0] == 2
        assert result["team_name"].iloc[0] == "Acadie-Bathurst, Titan"


# ===========================================================================
# Bug 7 — _fetch loses URL context on JSON decode errors
# ===========================================================================

class TestFetchJsonErrorIncludesUrl:
    """When clean_jsonp or json.loads raises, the exception propagates with no
    indication of which URL triggered it. The URL should appear in the error."""

    def test_jsonp_decode_error_includes_url(self):
        """For non-NHL leagues: if the JSONP body is malformed, the URL must
        appear in the raised exception so the caller can diagnose it."""
        scraper = _make_scraper("ahl", bootstrap={})
        bad_resp = MagicMock(spec=requests.Response)
        bad_resp.status_code = 200
        bad_resp.raise_for_status.return_value = None
        bad_resp.text = "callback({{NOT VALID JSON"
        scraper.session.get.return_value = bad_resp

        target_url = "https://example.com/api/pbp?game_id=999"
        with pytest.raises(Exception) as exc_info:
            scraper._fetch(target_url, cache_ttl=0)

        assert target_url in str(exc_info.value), (
            f"Expected URL '{target_url}' in exception message, got: {exc_info.value}"
        )

    def test_nhl_json_decode_error_includes_url(self):
        """For NHL: if response.json() raises, the URL must be in the error."""
        scraper = _make_scraper("nhl")
        bad_resp = MagicMock(spec=requests.Response)
        bad_resp.status_code = 200
        bad_resp.raise_for_status.return_value = None
        bad_resp.json.side_effect = json.JSONDecodeError("Expecting value", "", 0)
        scraper.session.get.return_value = bad_resp

        target_url = "https://api-web.nhle.com/v1/gamecenter/123/play-by-play"
        with pytest.raises(Exception) as exc_info:
            scraper._fetch(target_url, cache_ttl=0)

        assert target_url in str(exc_info.value), (
            f"Expected URL '{target_url}' in exception message, got: {exc_info.value}"
        )


# ===========================================================================
# Bug 1 — bootstrap failure is completely silent (no warning logged)
# ===========================================================================

class TestBootstrapFailureLogs:
    """_fetch_bootstrap_on_init catches all exceptions and returns None without
    logging anything. A warning must be emitted so operators know the metadata
    is unavailable."""

    def test_bootstrap_fetch_failure_logs_warning(self, scrapernhl_caplog):
        scraper = HockeyScraper("ahl")
        scraper.session = MagicMock()
        scraper.cache = MagicMock()
        scraper.cache.get.return_value = None
        scraper.session.get.side_effect = ConnectionError("network down")

        # Accessing bootstrap_data triggers _fetch_bootstrap_on_init
        _ = scraper.bootstrap_data

        warning_msgs = [r.message for r in scrapernhl_caplog.records
                        if r.levelno >= logging.WARNING]
        assert warning_msgs, (
            "Expected a WARNING when bootstrap fetch fails, but none was logged"
        )


# ===========================================================================
# Bug 2 — _get_season_bootstrap silent fallback
# ===========================================================================

class TestGetSeasonBootstrapFallbackLogs:
    """_get_season_bootstrap falls back to current-season bootstrap silently
    when fetching a non-current season fails. A warning must be logged so
    callers know they got stale/wrong metadata."""

    def test_fallback_to_current_bootstrap_logs_warning(self, scrapernhl_caplog):
        current_bootstrap = {"regularSeasons": [{"id": "90"}], "teamsNoAll": []}
        scraper = _make_scraper("ahl", bootstrap={"ahl": current_bootstrap})

        # Force bootstrap() to raise so _get_season_bootstrap must fall back
        with patch.object(scraper, "bootstrap", side_effect=RuntimeError("timeout")):
            scraper._get_season_bootstrap(season=85)

        # Should have returned the fallback, but also warned
        warning_msgs = [r.message for r in scrapernhl_caplog.records
                        if r.levelno >= logging.WARNING]
        assert warning_msgs, (
            "Expected a WARNING when _get_season_bootstrap falls back, but none was logged"
        )


# ===========================================================================
# Bug 3 — _scan_gap_seasons swallows exceptions with no log
# ===========================================================================

class TestScanGapSeasonsLogs:
    """When probing a gap season fails (network error, bad JSON, etc.) the
    exception is silently swallowed with `except Exception: continue`. At least
    a DEBUG log must be emitted so the gap is traceable."""

    def test_failed_gap_probe_emits_log(self, scrapernhl_caplog):
        scraper = _make_scraper("qmjhl", bootstrap={
            "qmjhl": {
                "regularSeasons": [
                    {"id": "208", "name": "2022-23"},
                    {"id": "211", "name": "2023-24"},
                ],
                "playoffSeasons": [],
                "seasons": [],
            }
        })

        # _scan_gap_seasons will probe season id 209 and 210.
        # Make every _fetch call raise to simulate network failure.
        with patch.object(scraper, "_fetch", side_effect=ConnectionError("fail")):
            scraper._scan_gap_seasons()

        all_msgs = [r.message for r in scrapernhl_caplog.records]
        assert all_msgs, (
            "Expected at least a DEBUG log when a gap-season probe fails, got nothing"
        )


# ===========================================================================
# Bug 8 — validate_season never called for non-NHL methods
# ===========================================================================

class TestValidateSeasonCalledForNonNHL:
    """validate_season is defined in utils.py but never imported or called in
    client.py. Passing an NHL-format season ID (e.g. 20242025) to an AHL
    scraper should raise ValueError, but currently silently makes a bad
    API call."""

    def test_nhl_format_season_rejected_for_ahl_pbp(self):
        """20242025 is an NHL season ID — must be rejected for AHL."""
        scraper = _make_scraper("ahl", bootstrap={})
        with pytest.raises(ValueError, match="(?i)season"):
            scraper.play_by_play(game_id=1027781, season_id=20242025)

    def test_nhl_format_season_rejected_for_ahl_standings(self):
        scraper = _make_scraper("ahl", bootstrap={})
        # season is a method param, not season_id here
        with patch.object(scraper, "_fetch", return_value={}):
            with pytest.raises(ValueError, match="(?i)season"):
                scraper.standings(season=20242025)

    def test_valid_ahl_season_accepted(self):
        scraper = _make_scraper("ahl", bootstrap={})
        with patch.object(scraper, "_fetch", return_value={}):
            with patch("scrapernhl.client.parse_standings", return_value=[]):
                with patch("scrapernhl.client.enrich_standings",
                           return_value=pd.DataFrame()):
                    # Should not raise
                    scraper.standings(season=90)

    def test_nhl_season_id_still_valid_for_nhl(self):
        scraper = _make_scraper("nhl")
        with patch.object(scraper, "_fetch", return_value={"plays": []}):
            # Should not raise — 20242025 is valid for NHL
            result = scraper.play_by_play(game_id=2024020001, season_id=20242025)
        assert isinstance(result, pd.DataFrame)


# ===========================================================================
# Bug 6 — shared session singleton means scrapers can't be independently reset
# ===========================================================================

class TestSessionsAreIndependent:
    """get_session() returns the same singleton for every HockeyScraper.
    Two separate scrapers should have independent sessions so a bad connection
    state in one does not bleed into the other."""

    def test_two_scrapers_have_different_session_objects(self):
        scraper1 = HockeyScraper("nhl")
        scraper2 = HockeyScraper("ahl")
        assert scraper1.session is not scraper2.session, (
            "Both scrapers share the same session singleton — "
            "a corrupted connection pool affects all instances"
        )
