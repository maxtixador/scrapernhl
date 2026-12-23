"""Unit tests for scrapernhl.transform — pure functions, no I/O."""

import warnings

import numpy as np
import pandas as pd
import pytest

from scrapernhl.config import LEAGUES, get_ot_period_length
from scrapernhl.transform import (
    _add_metadata,
    _calculate_scores,
    _expand_on_ice,
    _normalize_events,
    _normalize_periods,
    _normalize_strength,
    join_tracking_with_pbp,
    nhlify_goals,
    summarize_tracking_df,
    tracking_dict_to_df,
    transform_pbp,
)

# ---------------------------------------------------------------------------
# transform_pbp — top-level entrypoint
# ---------------------------------------------------------------------------

class TestTransformPBPEmpty:
    def test_empty_events_returns_empty_dataframe(self):
        result = transform_pbp([], "nhl")
        assert isinstance(result, pd.DataFrame)
        assert result.empty

    def test_empty_events_ahl(self):
        result = transform_pbp([], "ahl")
        assert isinstance(result, pd.DataFrame)
        assert result.empty

    def test_empty_events_ohl(self):
        result = transform_pbp([], "ohl")
        assert isinstance(result, pd.DataFrame)
        assert result.empty


class TestHistoricalOTLength:
    def test_whl_regular_season_ot_length_is_five_minutes_before_and_after_2015_change(self):
        assert get_ot_period_length(LEAGUES["whl"], season_id=249) == 300
        assert get_ot_period_length(LEAGUES["whl"], season_id=251) == 300

    def test_qmjhl_regular_season_ot_length_is_five_minutes_before_and_after_2015_change(self):
        assert get_ot_period_length(LEAGUES["qmjhl"], season_id=178) == 300
        assert get_ot_period_length(LEAGUES["qmjhl"], season_id=181) == 300


class TestTransformPBPNHL:
    def test_returns_dataframe(self):
        events = [{"typeDescKey": "shot-on-goal", "timeInPeriod": "05:20"}]
        result = transform_pbp(events, "nhl")
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 1

    def test_adds_league_column_uppercase(self):
        events = [{"typeDescKey": "faceoff", "timeInPeriod": "00:00"}]
        result = transform_pbp(events, "nhl")
        assert "league" in result.columns
        assert result["league"].iloc[0] == "NHL"

    def test_adds_game_id_when_provided(self):
        events = [{"typeDescKey": "shot-on-goal", "timeInPeriod": "05:00"}]
        result = transform_pbp(events, "nhl", game_id=2023020001)
        assert "game_id" in result.columns
        assert result["game_id"].iloc[0] == 2023020001

    def test_no_game_id_column_when_not_provided(self):
        events = [{"typeDescKey": "shot-on-goal", "timeInPeriod": "05:00"}]
        result = transform_pbp(events, "nhl")
        assert "game_id" not in result.columns

    def test_adds_scraped_at_column(self):
        events = [{"typeDescKey": "faceoff", "timeInPeriod": "00:00"}]
        result = transform_pbp(events, "nhl")
        assert "scraped_at" in result.columns
        assert result["scraped_at"].iloc[0] != ""

    def test_normalizes_event_to_lowercase(self):
        events = [{"typeDescKey": "Shot-On-Goal", "timeInPeriod": "05:00"}]
        result = transform_pbp(events, "nhl")
        assert result["event"].iloc[0] == "shot-on-goal"

    def test_computes_time_seconds(self):
        events = [{"typeDescKey": "faceoff", "timeInPeriod": "01:30"}]
        result = transform_pbp(events, "nhl")
        assert "time_seconds" in result.columns
        assert result["time_seconds"].iloc[0] == 90

    def test_multiple_events_preserved(self):
        events = [
            {"typeDescKey": "faceoff", "timeInPeriod": "00:00"},
            {"typeDescKey": "shot-on-goal", "timeInPeriod": "05:20"},
            {"typeDescKey": "goal", "timeInPeriod": "10:00"},
        ]
        result = transform_pbp(events, "nhl")
        assert len(result) == 3

    def test_drops_nested_source_payload_after_flattening(self):
        events = [
            {
                "typeDescKey": "shot-on-goal",
                "timeInPeriod": "05:20",
                "periodDescriptor": {"number": 1},
                "details": {"eventOwnerTeamId": 8, "xCoord": 10, "yCoord": -5},
            }
        ]

        result = transform_pbp(events, "nhl")

        assert "details" not in result.columns
        assert "periodDescriptor" not in result.columns
        assert result["eventOwnerTeamId"].iloc[0] == 8
        assert result["x"].iloc[0] == 10

    def test_hockeytech_a_drops_nested_player_payload_after_flattening(self):
        events = [
            {
                "event": "shot",
                "period": "1",
                "time": "02:00",
                "shooter": {"id": "10", "firstName": "Ada", "lastName": "Lovelace"},
                "goalie": {"id": "30", "firstName": "Grace", "lastName": "Hopper"},
            }
        ]

        result = transform_pbp(events, "ahl")

        assert "shooter" not in result.columns
        assert "goalie" not in result.columns
        assert result["shooterId"].iloc[0] == "10"
        assert result["goalieId"].iloc[0] == "30"

    def test_hockeytech_b_derives_team_code_and_drops_nested_player_payloads(self):
        events = [
            {
                "event": "goalie_change",
                "period_id": "1",
                "time": "0:00",
                "team_id": "2",
                "team_code": "Bat",
            },
            {
                "event": "goalie_change",
                "period_id": "1",
                "time": "0:00",
                "team_id": "3",
                "team_code": "Cap",
            },
            {
                "event": "faceoff",
                "period": "1",
                "time": "00:01:00",
                "win_team_id": "3",
                "home_player_id": "10",
                "visitor_player_id": "20",
            },
            {
                "event": "shot",
                "period_id": "1",
                "time": "02:00",
                "team_id": "3",
                "player_id": "99",
                "player": {"player_id": "99", "team_id": "3", "team_code": "Cap"},
            },
            {
                "event": "hit",
                "period": "1",
                "time": "00:03:00",
                "team_id": "2",
                "player_id": "88",
                "hitter": {"player_id": "88", "team_id": "2", "team_code": "Bat"},
            },
            {
                "event": "goal",
                "period": "1st",
                "period_id": "1",
                "time": "4:00",
                "team_id": "3",
                "goal_player_id": "77",
                "goal_scorer": {"player_id": "77", "team_id": "3", "team_code": "Cap"},
                "assist1_player": {"player_id": "66", "team_id": "3", "team_code": "Cap"},
            },
        ]

        result = transform_pbp(events, "qmjhl", nhlify=False)

        assert result["team_id"].tolist() == [2, 3, 3, 3, 2, 3]
        assert result["team_code"].tolist() == ["Bat", "Cap", "Cap", "Cap", "Bat", "Cap"]
        assert result.loc[result["event"].eq("hit"), "player_team_id"].iloc[0] == 2
        for column in ["player", "goal_scorer", "assist1_player", "hitter"]:
            assert column not in result.columns


# ---------------------------------------------------------------------------
# _normalize_periods
# ---------------------------------------------------------------------------

class TestNormalizePeriods:
    @pytest.mark.parametrize(("league", "overtime"), [("ahl", "OT1"), ("ohl", "OT")])
    def test_string_periods_normalize_without_pandas_warnings(self, league, overtime):
        df = pd.DataFrame({
            "period": pd.Series(["1", overtime, None], dtype="string"),
            "period_id": [1, 4, None],
            "event": ["shot", "shot", "shootout"],
        })

        with warnings.catch_warnings():
            warnings.simplefilter("error", FutureWarning)
            warnings.simplefilter("error", DeprecationWarning)
            result = _normalize_periods(df, league)

        assert result["period"].iloc[:2].tolist() == [1, 4]
        assert pd.isna(result["period"].iloc[2])

    def test_nhl_numeric_periods_unchanged(self):
        df = pd.DataFrame({"period": [1, 2, 3, 4]})
        result = _normalize_periods(df, "nhl")
        assert list(result["period"].astype(int)) == [1, 2, 3, 4]

    def test_ohl_text_periods_1st_2nd_3rd_ot(self):
        df = pd.DataFrame({"period": ["1st", "2nd", "3rd", "OT"]})
        result = _normalize_periods(df, "ohl")
        assert list(result["period"].astype(int)) == [1, 2, 3, 4]

    def test_whl_text_periods_same_as_ohl(self):
        df = pd.DataFrame({"period": ["1st", "2nd", "3rd", "OT"]})
        result = _normalize_periods(df, "whl")
        assert list(result["period"].astype(int)) == [1, 2, 3, 4]

    def test_qmjhl_ot_mapped_to_4(self):
        df = pd.DataFrame({"period": ["OT"]})
        result = _normalize_periods(df, "qmjhl")
        assert result["period"].iloc[0] == 4

    def test_qmjhl_2nd_ot_mapped_to_5(self):
        df = pd.DataFrame({"period": ["2nd OT"]})
        result = _normalize_periods(df, "qmjhl")
        assert result["period"].iloc[0] == 5

    def test_qmjhl_3rd_ot_mapped_to_6(self):
        df = pd.DataFrame({"period": ["3rd OT"]})
        result = _normalize_periods(df, "qmjhl")
        assert result["period"].iloc[0] == 6

    def test_ahl_ot1_mapped_to_4(self):
        df = pd.DataFrame({"period": ["OT1"]})
        result = _normalize_periods(df, "ahl")
        assert result["period"].iloc[0] == 4

    def test_ahl_ot2_mapped_to_5(self):
        df = pd.DataFrame({"period": ["OT2"]})
        result = _normalize_periods(df, "ahl")
        assert result["period"].iloc[0] == 5

    def test_pwhl_ot1_mapped_to_4(self):
        df = pd.DataFrame({"period": ["OT1"]})
        result = _normalize_periods(df, "pwhl")
        assert result["period"].iloc[0] == 4

    def test_pwhl_ot2_mapped_to_5(self):
        df = pd.DataFrame({"period": ["OT2"]})
        result = _normalize_periods(df, "pwhl")
        assert result["period"].iloc[0] == 5

    def test_missing_period_column_returns_df_unchanged(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _normalize_periods(df, "nhl")
        assert "period" not in result.columns
        assert "event" in result.columns

    def test_ahl_numeric_string_periods(self):
        df = pd.DataFrame({"period": ["1", "2", "3"]})
        result = _normalize_periods(df, "ahl")
        assert list(result["period"].astype(int)) == [1, 2, 3]


# ---------------------------------------------------------------------------
# _normalize_events
# ---------------------------------------------------------------------------

class TestNormalizeEvents:
    def test_nhl_type_desc_key_becomes_event(self):
        df = pd.DataFrame({"typeDescKey": ["Shot-On-Goal", "GOAL"]})
        result = _normalize_events(df, "nhl")
        assert "event" in result.columns
        assert list(result["event"]) == ["shot-on-goal", "goal"]

    def test_ahl_event_normalized_to_lowercase(self):
        df = pd.DataFrame({"event": ["Shot", "GOAL", "Penalty"]})
        result = _normalize_events(df, "ahl")
        assert list(result["event"]) == ["shot", "goal", "penalty"]

    def test_ohl_event_normalized_to_lowercase(self):
        df = pd.DataFrame({"event": ["FACEOFF", "Blocked-Shot"]})
        result = _normalize_events(df, "ohl")
        assert list(result["event"]) == ["faceoff", "blocked-shot"]

    def test_event_strips_whitespace(self):
        df = pd.DataFrame({"event": ["  goal  ", " shot "]})
        result = _normalize_events(df, "ahl")
        assert list(result["event"]) == ["goal", "shot"]

    def test_missing_source_column_does_not_add_event(self):
        df = pd.DataFrame({"unrelated_col": ["foo"]})
        result = _normalize_events(df, "ohl")
        assert "event" not in result.columns


# ---------------------------------------------------------------------------
# _normalize_strength
# ---------------------------------------------------------------------------

class TestNormalizeStrength:
    def test_nhl_data_unchanged(self):
        df = pd.DataFrame({"strength": ["even", "powerPlay"]})
        result = _normalize_strength(df, "nhl")
        assert list(result["strength"]) == ["even", "powerPlay"]

    def test_hockeytech_empty_goal_type_name_becomes_ev(self):
        df = pd.DataFrame({"goal_type_name": ["", "PP", ""]})
        result = _normalize_strength(df, "ahl")
        assert list(result["goal_type_name"]) == ["EV", "PP", "EV"]

    def test_hockeytech_en_becomes_en_ev(self):
        df = pd.DataFrame({"goal_type_name": ["EN"]})
        result = _normalize_strength(df, "ahl")
        assert result["goal_type_name"].iloc[0] == "EN.EV"

    def test_hockeytech_goal_type_column(self):
        df = pd.DataFrame({"goal_type": ["", "SH"]})
        result = _normalize_strength(df, "ohl")
        assert result["goal_type"].iloc[0] == "EV"
        assert result["goal_type"].iloc[1] == "SH"

    def test_no_goal_type_columns_unchanged(self):
        df = pd.DataFrame({"event": ["goal"]})
        result = _normalize_strength(df, "ahl")
        assert "goal_type_name" not in result.columns
        assert "goal_type" not in result.columns


# ---------------------------------------------------------------------------
# On-ice player expansion
# ---------------------------------------------------------------------------

class TestExpandOnIce:
    def test_ignores_numpy_no_value_sentinel(self):
        df = pd.DataFrame(
            {
                "plus": [
                    np._NoValue,
                    [{"player_id": "10"}, {"id": "20"}],
                    None,
                ]
            }
        )

        result = _expand_on_ice(df, "plus")

        assert result["plusPlayer1Id"].iloc[1] == "10"
        assert result["plusPlayer2Id"].iloc[1] == "20"
        assert result.loc[[0, 2], ["plusPlayer1Id", "plusPlayer2Id"]].isna().all().all()


# ---------------------------------------------------------------------------
# Goal Replay Tracking
# ---------------------------------------------------------------------------

class TestTrackingDictToDF:
    def test_enriches_tracking_rows_with_roster_metadata(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                    "puck": {"id": "puck", "x": 1210, "y": 500, "playerId": None, "teamId": None},
                },
            }
        ]
        roster = [
            {
                "playerId": 1,
                "firstName": {"default": "Ada"},
                "lastName": {"default": "Lovelace"},
                "positionCode": "C",
                "sweaterNumber": "16",
            }
        ]

        result = tracking_dict_to_df(frames, roster=roster, extra=False)

        player_row = result.loc[result["playerId"].eq(1)].iloc[0]
        assert player_row["fullName"] == "Ada Lovelace"
        assert player_row["positionCode"] == "C"
        assert player_row["sweaterNumber"] == "16"

    def test_adds_pbp_style_and_raw_coordinate_columns(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]

        result = tracking_dict_to_df(frames, extra=False)

        row = result.iloc[0]
        assert row["raw_x"] == 1200
        assert row["raw_y"] == 510
        assert row["x"] == row["rink_x"]
        assert row["y"] == row["rink_y"]
        assert row["x"] == 0.0
        assert row["y"] == 0.0

    def test_applies_event_and_game_context_columns(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]

        result = tracking_dict_to_df(
            frames,
            event_context={"eventType": "goal", "scoringPlayerId": 1},
            game_context={"gameId": 2023020001, "homeTeam": "HOM"},
            extra=False,
        )

        row = result.iloc[0]
        assert row["eventType"] == "goal"
        assert row["scoringPlayerId"] == 1
        assert row["gameId"] == 2023020001
        assert row["homeTeam"] == "HOM"

    def test_derives_entity_and_event_team_context_columns(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "home-player": {"id": "home-player", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                    "away-player": {"id": "away-player", "x": 1100, "y": 500, "playerId": 2, "teamId": 20},
                    "puck": {"id": "puck", "x": 1210, "y": 500, "playerId": None, "teamId": None},
                },
            }
        ]

        result = tracking_dict_to_df(
            frames,
            event_context={"eventTeamId": 10},
            game_context={"homeTeamId": 10, "homeTeam": "MTL", "awayTeamId": 20, "awayTeam": "TOR"},
            extra=False,
        )

        home_row = result.loc[result["entity_id"].eq("home-player")].iloc[0]
        away_row = result.loc[result["entity_id"].eq("away-player")].iloc[0]
        puck_row = result.loc[result["entity_id"].eq("puck")].iloc[0]

        assert home_row["entityTeam"] == "MTL"
        assert home_row["entityTeamSide"] == "home"
        assert bool(home_row["isHomeTeam"]) is True
        assert bool(home_row["isEventTeam"]) is True
        assert home_row["eventTeam"] == "MTL"
        assert home_row["eventTeamSide"] == "home"

        assert away_row["entityTeam"] == "TOR"
        assert away_row["entityTeamSide"] == "away"
        assert bool(away_row["isHomeTeam"]) is False
        assert bool(away_row["isEventTeam"]) is False

        assert puck_row["entityTeamSide"] == "unknown"
        assert bool(puck_row["isHomeTeam"]) is False
        assert bool(puck_row["isEventTeam"]) is False

    def test_derives_attacking_direction_and_zone_context(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "home-player": {"id": "home-player", "x": 1800, "y": 510, "playerId": 1, "teamId": 10},
                    "away-player": {"id": "away-player", "x": 600, "y": 510, "playerId": 2, "teamId": 20},
                },
            }
        ]

        result = tracking_dict_to_df(
            frames,
            event_context={
                "eventTeamId": 10,
                "homeTeamDefendingSide": "left",
                "eventZoneCode": "O",
                "eventXCoord": 80,
                "eventYCoord": 10,
            },
            game_context={"homeTeamId": 10, "homeTeam": "MTL", "awayTeamId": 20, "awayTeam": "TOR"},
            extra=False,
        )

        home_row = result.loc[result["entity_id"].eq("home-player")].iloc[0]
        away_row = result.loc[result["entity_id"].eq("away-player")].iloc[0]

        assert home_row["eventTeamAttackingSide"] == "right"
        assert home_row["eventTeamDefendingSide"] == "left"
        assert home_row["entityAttackingSide"] == "right"
        assert home_row["entityZone"] == "O"
        assert home_row["eventTeamZone"] == "O"
        assert home_row["eventZoneCode"] == "O"

        assert away_row["entityAttackingSide"] == "left"
        assert away_row["entityZone"] == "O"
        assert away_row["eventTeamZone"] == "D"

    def test_puck_rows_remain_unenriched(self):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "puck": {"id": "puck", "x": 1210, "y": 500, "playerId": None, "teamId": None},
                },
            }
        ]

        result = tracking_dict_to_df(frames, roster=[], extra=False)

        assert bool(result["is_puck"].iloc[0]) is True
        assert "fullName" not in result.columns

    @pytest.mark.requires_pyarrow
    def test_sprite_sweater_numbers_allow_parquet_with_puck_rows(self, tmp_path):
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "player": {"id": 1, "x": 1200, "y": 510, "playerId": 1, "teamId": 10, "sweaterNumber": 9},
                    "puck": {"id": 0, "x": 1200, "y": 510, "playerId": "", "teamId": "", "sweaterNumber": ""},
                },
            }
        ]
        roster = [{"playerId": 1, "sweaterNumber": "9"}]

        result = tracking_dict_to_df(frames, roster=roster, extra=False)

        assert str(result["sweaterNumber_x"].dtype) == "Int64"
        assert result.loc[result["entity_id"].eq("player"), "sweaterNumber_x"].iloc[0] == 9
        assert pd.isna(result.loc[result["entity_id"].eq("puck"), "sweaterNumber_x"].iloc[0])
        result.to_parquet(tmp_path / "replay.parquet")


# ---------------------------------------------------------------------------
# Goal replay analysis helpers
# ---------------------------------------------------------------------------

class TestGoalReplayAnalysisHelpers:
    def test_join_tracking_with_pbp_merges_selected_event_columns(self):
        tracking = pd.DataFrame(
            {
                "eventId": [123, 123],
                "entity_id": ["p1", "p2"],
                "rink_x": [10.0, -5.0],
            }
        )
        pbp = pd.DataFrame(
            {
                "eventId": [123, 124],
                "event": ["goal", "shot-on-goal"],
                "xCoord": [80, 30],
                "strength": ["5v4", "5v5"],
            }
        )

        result = join_tracking_with_pbp(tracking, pbp, columns=["event", "xCoord"])

        assert list(result.columns) == ["eventId", "entity_id", "rink_x", "event", "xCoord"]
        assert result["event"].tolist() == ["goal", "goal"]
        assert result["xCoord"].tolist() == [80, 80]

    def test_summarize_tracking_df_returns_entity_level_metrics(self):
        tracking = pd.DataFrame(
            {
                "entity_id": ["p1", "p1", "p1", "p2", "p2"],
                "playerId": [1, 1, 1, 2, 2],
                "fullName": ["Ada Lovelace", "Ada Lovelace", "Ada Lovelace", "Grace Hopper", "Grace Hopper"],
                "teamId": [10, 10, 10, 20, 20],
                "entityTeam": ["MTL", "MTL", "MTL", "TOR", "TOR"],
                "entityTeamSide": ["home", "home", "home", "away", "away"],
                "timeStamp": [100, 101, 102, 100, 102],
                "rink_x": [0.0, 10.0, 15.0, 5.0, -5.0],
                "rink_y": [0.0, 0.0, 5.0, 5.0, 5.0],
                "speed": [np.nan, 10.0, 5.0, np.nan, 5.0],
            }
        )

        result = summarize_tracking_df(tracking)

        player_one = result.loc[result["entity_id"].eq("p1")].iloc[0]
        assert player_one["framesTracked"] == 3
        assert player_one["duration"] == 2
        assert player_one["startRinkX"] == 0.0
        assert player_one["endRinkX"] == 15.0
        assert player_one["netDistance"] > 15.0
        assert player_one["distanceTravelled"] > 15.0
        assert player_one["maxSpeed"] == 10.0
        assert player_one["timeToGoalStart"] == 2
        assert player_one["timeToGoalEnd"] == 0


# ---------------------------------------------------------------------------
# _calculate_scores
# ---------------------------------------------------------------------------

class TestCalculateScores:
    def test_cumulative_home_and_away_goals(self):
        df = pd.DataFrame({
            "event": ["shot", "goal", "shot", "goal", "goal"],
            "home": [1, 1, 0, 0, 1],
        })
        result = _calculate_scores(df)
        assert "score_home" in result.columns
        assert "score_away" in result.columns
        assert result["score_home"].iloc[-1] == 2
        assert result["score_away"].iloc[-1] == 1

    def test_no_event_column_returns_unchanged(self):
        df = pd.DataFrame({"period": [1, 2]})
        result = _calculate_scores(df)
        assert "score_home" not in result.columns

    def test_all_home_goals(self):
        df = pd.DataFrame({
            "event": ["goal", "goal", "goal"],
            "home": ["1", "1", "1"],  # HockeyTech sends string "1"/"0"
        })
        result = _calculate_scores(df)
        assert list(result["score_home"]) == [1, 2, 3]
        assert list(result["score_away"]) == [0, 0, 0]

    def test_all_away_goals(self):
        df = pd.DataFrame({
            "event": ["goal", "goal"],
            "home": ["0", "0"],
        })
        result = _calculate_scores(df)
        assert list(result["score_home"]) == [0, 0]
        assert list(result["score_away"]) == [1, 2]

    def test_no_goals_scores_remain_zero(self):
        df = pd.DataFrame({
            "event": ["faceoff", "shot", "blocked-shot"],
            "home": [1, 0, 1],
        })
        result = _calculate_scores(df)
        assert result["score_home"].max() == 0
        assert result["score_away"].max() == 0

    def test_internal_columns_removed(self):
        df = pd.DataFrame({"event": ["goal"], "home": [1]})
        result = _calculate_scores(df)
        assert "_home_goal" not in result.columns
        assert "_away_goal" not in result.columns

    def test_missing_home_column_still_returns_score_columns(self):
        # Events without 'home' key: scores should all be zero (no team tracking)
        df = pd.DataFrame({"event": ["shot", "goal", "shot"]})
        result = _calculate_scores(df)
        assert "score_home" in result.columns
        assert "score_away" in result.columns


# ---------------------------------------------------------------------------
# _add_metadata
# ---------------------------------------------------------------------------

class TestAddMetadata:
    def test_adds_league_column_uppercase(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _add_metadata(df, "nhl")
        assert result["league"].iloc[0] == "NHL"

    def test_ahl_league_uppercase(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _add_metadata(df, "ahl")
        assert result["league"].iloc[0] == "AHL"

    def test_adds_game_id_when_provided(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _add_metadata(df, "ahl", game_id=99999)
        assert result["game_id"].iloc[0] == 99999

    def test_no_game_id_column_when_not_provided(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _add_metadata(df, "nhl")
        assert "game_id" not in result.columns

    def test_adds_scraped_at_iso_timestamp(self):
        df = pd.DataFrame({"event": ["shot"]})
        result = _add_metadata(df, "nhl")
        assert "scraped_at" in result.columns
        ts = result["scraped_at"].iloc[0]
        assert "T" in ts  # ISO-8601 format


# ---------------------------------------------------------------------------
# nhlify_goals
# ---------------------------------------------------------------------------

class TestNhlifyGoals:
    def test_merges_shot_and_goal_at_same_time(self):
        df = pd.DataFrame({
            "event": ["shot", "goal"],
            "period": [1, 1],
            "time_seconds": [300.0, 300.0],
            "game_seconds": [300.0, 300.0],
            "x_location": [150.0, None],
            "y_location": [200.0, None],
            "home": ["1", "1"],
        })
        result = nhlify_goals(df)
        assert len(result) == 1
        assert result["event"].iloc[0] == "goal"
        assert result["x_location"].iloc[0] == 150.0

    def test_shot_coordinates_copied_to_goal(self):
        df = pd.DataFrame({
            "event": ["shot", "goal"],
            "period": [1, 1],
            "time_seconds": [600.0, 600.0],
            "game_seconds": [600.0, 600.0],
            "x_location": [80.0, None],
            "y_location": [10.0, None],
            "home": ["0", "0"],
        })
        result = nhlify_goals(df)
        assert len(result) == 1
        assert result["x_location"].iloc[0] == 80.0
        assert result["y_location"].iloc[0] == 10.0

    def test_does_not_merge_different_team_events(self):
        df = pd.DataFrame({
            "event": ["shot", "goal"],
            "period": [2, 2],
            "time_seconds": [700.0, 700.0],
            "game_seconds": [1900.0, 1900.0],
            "x_location": [100.0, None],
            "y_location": [50.0, None],
            "home": ["1", "0"],  # different teams
        })
        result = nhlify_goals(df)
        # Both rows kept since teams differ
        assert len(result) == 2

    def test_does_not_merge_events_at_different_times(self):
        df = pd.DataFrame({
            "event": ["shot", "goal"],
            "period": [1, 1],
            "time_seconds": [300.0, 310.0],  # different times
            "game_seconds": [300.0, 310.0],
            "home": ["1", "1"],
        })
        result = nhlify_goals(df)
        assert len(result) == 2

    def test_empty_dataframe_returned_unchanged(self):
        df = pd.DataFrame()
        result = nhlify_goals(df)
        assert result.empty

    def test_no_matching_shots_unchanged(self):
        df = pd.DataFrame({
            "event": ["faceoff", "penalty", "goal"],
            "period": [1, 1, 2],
            "time_seconds": [0.0, 400.0, 900.0],
            "game_seconds": [0.0, 400.0, 2100.0],
            "home": ["1", "0", "1"],
        })
        result = nhlify_goals(df)
        assert len(result) == 3

    def test_penalty_shot_also_merged(self):
        df = pd.DataFrame({
            "event": ["penaltyshot", "goal"],
            "period": [3, 3],
            "time_seconds": [900.0, 900.0],
            "game_seconds": [2700.0 + 900.0, 2700.0 + 900.0],
            "x_location": [88.0, None],
            "y_location": [0.0, None],
            "home": ["1", "1"],
        })
        result = nhlify_goals(df)
        assert len(result) == 1
        assert result["event"].iloc[0] == "goal"
        assert result["x_location"].iloc[0] == 88.0
