"""Unit tests for NHL legacy strength helpers."""

import asyncio
import threading

import pandas as pd
import pytest

from scrapernhl.dataset import normalize_table
from scrapernhl.nhl.game_pipeline import _build_shifts_dataframe
from scrapernhl.nhl.scraper_legacy import (
    _build_sweater_number_lookup,
    _fetch_scrape_game_sources,
    _fetch_scrape_game_sources_async,
    _map_numbers,
    _map_numbers_with_lookup,
    build_strength_segments_from_shifts,
    strengths_by_second_from_segments,
)
from scrapernhl.nhl.shift_events import build_shifts_events
from scrapernhl.nhl.stages import add_game_pbp_context, finalize_game_data
from scrapernhl.schema import normalize_public_table


@pytest.mark.parametrize(
    ("period", "period_number", "expected"),
    [("1", 1, 1), ("OT", 4, 4), ("broken", None, "broken")],
)
def test_shift_periods_use_parsed_number_and_keep_invalid_values(
    period, period_number, expected, scrapernhl_caplog
):
    shift = {
        "period": period,
        "period_number": period_number,
        "team_type": "Home",
        "jersey_number": 10,
        "start_time_in_period": "00:00",
        "start_time_remaining": "20:00",
        "end_time_in_period": "00:30",
        "end_time_remaining": "19:30",
    }
    parsed = {"home": {"shifts": [shift]}, "away": {"shifts": []}}
    api = {
        "gameType": 2,
        "homeTeam": {"id": 8, "abbrev": "MTL"},
        "awayTeam": {"id": 10, "abbrev": "TOR"},
        "rosterSpots": [{
            "teamId": 8,
            "sweaterNumber": 10,
            "playerId": 101,
            "firstName": {"default": "Player"},
            "lastName": {"default": "One"},
        }],
    }

    shifts = _build_shifts_dataframe(parsed, api, 2023020001)
    events = build_shifts_events(shifts)
    normalized_shifts = normalize_table(shifts, "shifts")
    normalized_events = normalize_table(events, "pbp")
    public_events = normalize_public_table(normalized_events, "game_pbp")

    assert normalized_shifts["period"].tolist() == [expected]
    assert public_events["period"].tolist() == [expected, expected]
    messages = [record.getMessage() for record in scrapernhl_caplog.records]
    if period == "broken":
        assert any("shifts.period contains invalid numeric values" in m for m in messages)
        assert any("game_pbp.period contains invalid numeric values" in m for m in messages)
    else:
        assert not any("period contains invalid numeric values" in m for m in messages)


class TestSweaterNumberLookup:
    def test_builds_lookup_without_mutating_values(self):
        roster = pd.DataFrame(
            [
                {"sweaterNumber": 10, "playerId": 101, "fullName": "Player One"},
                {"sweaterNumber": "30", "playerId": 130, "fullName": "Goalie"},
            ]
        )

        lookup = _build_sweater_number_lookup(roster, "playerId")

        assert lookup == {"10": 101, "30": 130}

    def test_map_numbers_with_lookup_matches_dataframe_helper(self):
        roster = pd.DataFrame(
            [
                {"sweaterNumber": "10", "playerId": 101, "fullName": "Player One"},
                {"sweaterNumber": "30", "playerId": 130, "fullName": "Goalie"},
            ]
        )
        html_numbers = [["10", "30"], ["10"], None]

        expected = _map_numbers(html_numbers, roster, "playerId")
        actual = _map_numbers_with_lookup(
            html_numbers,
            _build_sweater_number_lookup(roster, "playerId"),
        )

        assert actual == expected


class TestFetchScrapeGameSources:
    def test_sync_fetches_independent_sources_in_parallel(self, monkeypatch):
        started = threading.Barrier(3, timeout=5)

        def fake_html(game_id, return_raw=False):
            assert game_id == 2023020001
            assert return_raw is True
            started.wait()
            return (pd.DataFrame({"Event": ["SHOT"], "Per": ["1"], "Time": ["00:10"]}), {})

        def fake_api(game_id, add_goal_replay=False):
            assert game_id == 2023020001
            assert add_goal_replay is True
            started.wait()
            return {"id": game_id}

        def fake_shifts(game_id):
            assert game_id == 2023020001
            started.wait()
            return {"home": {"shifts": []}, "away": {"shifts": []}}

        monkeypatch.setattr("scrapernhl.nhl.game_pipeline.scrape_html_pbp", fake_html)
        monkeypatch.setattr("scrapernhl.nhl.scrapers.games.getGameData", fake_api)
        monkeypatch.setattr("scrapernhl.nhl.game_pipeline._fetch_parsed_shifts_report", fake_shifts)

        html_result, api, parsed_shifts = _fetch_scrape_game_sources(2023020001, True)

        assert isinstance(html_result[0], pd.DataFrame)
        assert api["id"] == 2023020001
        assert parsed_shifts["home"]["shifts"] == []

    @pytest.mark.anyio
    async def test_async_fetches_independent_sources_in_parallel(self, monkeypatch):
        started = threading.Barrier(3, timeout=5)

        async def fake_html(game_id, return_raw=False):
            assert game_id == 2023020001
            assert return_raw is True
            await asyncio.to_thread(started.wait)
            return (pd.DataFrame({"Event": ["SHOT"], "Per": ["1"], "Time": ["00:10"]}), {})

        def fake_api(game_id, add_goal_replay=False):
            assert game_id == 2023020001
            assert add_goal_replay is True
            started.wait()
            return {"id": game_id}

        async def fake_shifts(game_id):
            assert game_id == 2023020001
            await asyncio.to_thread(started.wait)
            return {"home": {"shifts": []}, "away": {"shifts": []}}

        monkeypatch.setattr("scrapernhl.nhl.game_pipeline.scrape_html_pbp_async", fake_html)
        monkeypatch.setattr("scrapernhl.nhl.scrapers.games.getGameData", fake_api)
        monkeypatch.setattr("scrapernhl.nhl.game_pipeline._fetch_parsed_shifts_report_async", fake_shifts)

        html_result, api, parsed_shifts = await _fetch_scrape_game_sources_async(2023020001, True)

        assert isinstance(html_result[0], pd.DataFrame)
        assert api["id"] == 2023020001
        assert parsed_shifts["away"]["shifts"] == []


class TestBuildStrengthSegmentsFromShifts:
    def test_builds_segments_from_shift_boundaries(self):
        shifts = pd.DataFrame(
            [
                {"elapsed_time_start": 0, "elapsed_time_end": 10, "isHome": 1, "positionCode": "C"},
                {"elapsed_time_start": 0, "elapsed_time_end": 10, "isHome": 1, "positionCode": "G"},
                {"elapsed_time_start": 0, "elapsed_time_end": 10, "isHome": 0, "positionCode": "C"},
                {"elapsed_time_start": 0, "elapsed_time_end": 10, "isHome": 0, "positionCode": "G"},
                {"elapsed_time_start": 5, "elapsed_time_end": 10, "isHome": 1, "positionCode": "L"},
            ]
        )

        result = build_strength_segments_from_shifts(shifts)

        expected = pd.DataFrame(
            [
                {
                    "t_start": 0,
                    "t_end": 5,
                    "home_skaters": 1,
                    "away_skaters": 1,
                    "home_goalie": 1,
                    "away_goalie": 1,
                    "pulled_home": 0,
                    "pulled_away": 0,
                },
                {
                    "t_start": 5,
                    "t_end": 10,
                    "home_skaters": 2,
                    "away_skaters": 1,
                    "home_goalie": 1,
                    "away_goalie": 1,
                    "pulled_home": 0,
                    "pulled_away": 0,
                },
            ]
        )

        pd.testing.assert_frame_equal(result.reset_index(drop=True), expected)

    def test_ignores_non_positive_intervals(self):
        shifts = pd.DataFrame(
            [
                {"elapsed_time_start": 5, "elapsed_time_end": 5, "isHome": 1, "positionCode": "C"},
                {"elapsed_time_start": 8, "elapsed_time_end": 3, "isHome": 0, "positionCode": "G"},
            ]
        )

        result = build_strength_segments_from_shifts(shifts)

        assert result.empty


class TestStrengthsBySecondFromSegments:
    def test_expands_segments_to_second_level_lookup(self):
        segments = pd.DataFrame(
            [
                {
                    "t_start": 0,
                    "t_end": 2,
                    "home_skaters": 5,
                    "away_skaters": 4,
                    "home_goalie": 1,
                    "away_goalie": 1,
                    "pulled_home": 0,
                    "pulled_away": 0,
                },
                {
                    "t_start": 2,
                    "t_end": 4,
                    "home_skaters": 6,
                    "away_skaters": 5,
                    "home_goalie": 0,
                    "away_goalie": 1,
                    "pulled_home": 1,
                    "pulled_away": 0,
                },
            ]
        )

        result = strengths_by_second_from_segments(segments)

        expected = pd.DataFrame(
            {
                "team_str_home": ["5v4", "5v4", "6v5", "6v5"],
                "team_str_away": ["4v5", "4v5", "5v6", "5v6"],
                "home_strength": ["5", "5", "6*", "6*"],
                "away_strength": ["4", "4", "5", "5"],
            },
            index=pd.Index([0, 1, 2, 3], name="elapsedTime"),
        )

        pd.testing.assert_frame_equal(result, expected)


class TestGamePbpContext:
    def test_shot_danger_handles_nullable_coordinates(self):
        df = pd.DataFrame({
            "Event": ["SHOT", "SHOT", "SHOT", "SHOT", "SHOT", "SHOT", "STOP"],
            "elapsedTime": [1, 2, 3, 4, 5, 6, 7],
            "x_off": pd.Series([79, 59, 29, pd.NA, 79, 59, 79], dtype="Float64"),
            "y_off": pd.Series([0, 0, 0, 0, pd.NA, pd.NA, 0], dtype="Float64"),
            "shot_distance_ft": pd.Series([10, 30, 60, pd.NA, 10, 30, 10], dtype="Float64"),
        })

        result = add_game_pbp_context(df)

        danger = result["shot_danger_tier"]
        assert danger.iloc[:3].tolist() == ["high", "medium", "low"]
        assert danger.iloc[3:5].isna().all()
        assert danger.iloc[5] == "medium"
        assert pd.isna(danger.iloc[6])

    def test_adds_clean_event_context_columns(self):
        df = pd.DataFrame(
            [
                {
                    "gameId": 2023020001,
                    "Event": "SHOT",
                    "eventType": "shot-on-goal",
                    "elapsedTime": 10,
                    "eventTeam": "MTL",
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 0,
                    "awayScore": 0,
                    "x_off": 70.0,
                    "y_off": 10.0,
                    "teamId_": 8,
                },
                {
                    "gameId": 2023020001,
                    "Event": "GOAL",
                    "eventType": "goal",
                    "elapsedTime": 12,
                    "eventTeam": "MTL",
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 1,
                    "awayScore": 0,
                    "x_off": 82.0,
                    "y_off": 4.0,
                    "teamId_": 8,
                },
            ]
        )

        result = add_game_pbp_context(df)

        assert "teamId_" not in result.columns
        assert "score_diff_for" in result.columns
        assert "score_state" in result.columns
        assert "seconds_since_last_event" in result.columns
        assert "distance_from_last_event" in result.columns
        assert "event_speed_from_last_event" in result.columns
        assert "is_rebound" in result.columns
        assert "shot_danger_tier" in result.columns

        second = result.iloc[1]
        assert second["score_diff_for"] == 1
        assert second["score_state"] == "leading"
        assert second["seconds_since_last_event"] == 2
        assert second["is_rebound"] == 1
        assert second["shot_danger_tier"] in {"high", "medium", "low"}

    def test_handles_nullable_score_masks_without_np_select_crash(self):
        df = pd.DataFrame(
            [
                {
                    "gameId": 2023020001,
                    "Event": "SHOT",
                    "eventType": "shot-on-goal",
                    "elapsedTime": 10,
                    "eventTeam": "MTL",
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": pd.NA,
                    "awayScore": 0,
                },
                {
                    "gameId": 2023020001,
                    "Event": "GOAL",
                    "eventType": "goal",
                    "elapsedTime": 12,
                    "eventTeam": "MTL",
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 1,
                    "awayScore": 0,
                },
            ]
        )

        result = add_game_pbp_context(df)

        assert "score_state" in result.columns
        assert result["score_state"].tolist() == ["tied", "leading"]

    def test_finalize_game_data_renames_and_drops_internal_columns(self):
        df = pd.DataFrame(
            [
                {
                    "Event": "GOAL",
                    "Per": 1,
                    "period": 1,
                    "Time": "00:10",
                    "timeInPeriod": "00:10",
                    "timeRemaining": "19:50",
                    "elapsedTime": 10,
                    "eventOwnerTeamId": 8,
                    "api_event": "goal",
                    "Description": "Ada scores",
                    "player1Id": 97,
                    "isGoalie": 0,
                    "isHome": 1,
                    "homeScore": 1,
                    "awayScore": 0,
                    "xCoord": 80.0,
                    "yCoord": 5.0,
                    "homeTeamDefendingSide": "left",
                    "eventTeam": "MTL",
                    "merge_idx": 0,
                    "html_event": "GOAL",
                    "timeRemaining_api": "19:50",
                    "typeCode_1": 505,
                }
            ]
        )

        result = finalize_game_data(
            df=df,
            shifts_events=pd.DataFrame(),
            shifts=pd.DataFrame({"playerId": pd.Series(dtype="Int64"), "positionCode": pd.Series(dtype="string")}),
            home_abbrev="MTL",
            away_abbrev="TOR",
            dedup_cols=lambda cols: cols,
        )

        assert "eventType" in result.columns
        assert "eventDescription" in result.columns
        assert "eventNumber" in result.columns
        assert "event_api" not in result.columns
        assert "Description" not in result.columns
        assert "#" not in result.columns
        assert "merge_idx" not in result.columns
        assert "timeRemaining_api" not in result.columns
        assert "typeCode_1" not in result.columns

    def test_finalize_game_data_maps_html_only_event_codes_to_event_type(self):
        df = pd.DataFrame(
            [
                {
                    "Event": "PGSTR",
                    "Per": 0,
                    "period": 0,
                    "Time": "00:00",
                    "timeInPeriod": "00:00",
                    "timeRemaining": "20:00",
                    "elapsedTime": 0,
                    "Description": "",
                    "player1Id": pd.NA,
                    "isGoalie": 0,
                    "isHome": pd.NA,
                    "homeScore": 0,
                    "awayScore": 0,
                    "merge_idx": 0,
                    "html_event": "PGSTR",
                },
                {
                    "Event": "ANTHEM",
                    "Per": 0,
                    "period": 0,
                    "Time": "00:00",
                    "timeInPeriod": "00:00",
                    "timeRemaining": "20:00",
                    "elapsedTime": 0,
                    "Description": "",
                    "player1Id": pd.NA,
                    "isGoalie": 0,
                    "isHome": pd.NA,
                    "homeScore": 0,
                    "awayScore": 0,
                    "merge_idx": 0,
                    "html_event": "ANTHEM",
                },
                {
                    "Event": "PEND",
                    "Per": 1,
                    "period": 1,
                    "Time": "20:00",
                    "timeInPeriod": "20:00",
                    "timeRemaining": "00:00",
                    "elapsedTime": 1200,
                    "Description": "",
                    "player1Id": pd.NA,
                    "isGoalie": 0,
                    "isHome": pd.NA,
                    "homeScore": 0,
                    "awayScore": 0,
                    "merge_idx": 0,
                    "html_event": "PEND",
                },
            ]
        )

        result = finalize_game_data(
            df=df,
            shifts_events=pd.DataFrame(),
            shifts=pd.DataFrame({"playerId": pd.Series(dtype="Int64"), "positionCode": pd.Series(dtype="string")}),
            home_abbrev="MTL",
            away_abbrev="TOR",
            dedup_cols=lambda cols: cols,
        )

        assert result["eventType"].tolist() == ["pregame-start", "anthem", "period-end"]
