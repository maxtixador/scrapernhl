"""Unit tests for scrapernhl.features."""

import json
from pathlib import Path

import pandas as pd
import pytest

from scrapernhl.dataset import GameBundle, validate_table
from scrapernhl.features import (
    FEATURE_REGISTRY,
    TARGET_BUILDERS,
    HistoricalPBPAnalyticsTables,
    PBPAnalyticsTables,
    build_event_feature_frame,
    build_historical_feature_frame,
    build_historical_nhl_pbp_analytics_tables,
    build_nhl_pbp_analytics_tables,
    build_replay_feature_frame,
    build_training_dataset,
)


class TestBuildReplayFeatureFrame:
    def test_builds_ml_friendly_replay_features(self):
        tracking = pd.DataFrame(
            {
                "entity_id": ["p1", "p1", "p2"],
                "player_id": [1, 1, 2],
                "time_stamp": [100, 101, 100],
                "rink_x": [10.0, 20.0, -15.0],
                "rink_y": [5.0, 10.0, 0.0],
                "entity_team_side": ["home", "home", "away"],
                "entity_team": ["MTL", "MTL", "TOR"],
                "event_id": [123, 123, 123],
                "event_xcoord": [80, 80, 80],
                "event_ycoord": [10, 10, 10],
                "scoring_player_id": [1, 1, 1],
                "shooting_player_id": [1, 1, 1],
                "assist1_player_id": [2, 2, 2],
                "event_team_id": [10, 10, 10],
                "team_id": [10, 10, 20],
            }
        )

        result = build_replay_feature_frame(tracking)

        row = result.loc[result["entity_id"].eq("p1")].iloc[0]
        assert "time_to_goal" in result.columns
        assert "distance_to_event" in result.columns
        assert "is_scorer" in result.columns
        assert "is_shooter" in result.columns
        assert "is_assist1" in result.columns
        assert row["is_scorer"] == 1
        assert row["is_shooter"] == 1
        assert row["is_assist1"] == 0


class TestEventAndHistoricalFeatures:
    def test_build_event_feature_frame_adds_time_and_score_features(self):
        pbp = pd.DataFrame(
            {
                "game_id": [2023020001],
                "event_id": [123],
                "period": [2],
                "time_in_period": ["10:00"],
                "time_remaining": ["10:00"],
                "home_score": [2],
                "away_score": [1],
                "event_team": ["MTL"],
                "home_team": ["MTL"],
                "away_team": ["TOR"],
                "event_type": ["goal"],
            }
        )

        result = build_event_feature_frame(pbp)

        row = result.iloc[0]
        assert row["score_diff_for"] == 1
        assert row["score_diff_against"] == -1
        assert row["seconds_remaining_in_period"] == 600
        assert row["is_home_event"] == 1

    def test_build_historical_feature_frame_combines_bundle_tables(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001],
                        "eventId": [123],
                        "period": [2],
                        "timeInPeriod": ["10:00"],
                        "timeRemaining": ["10:00"],
                        "homeScore": [2],
                        "awayScore": [1],
                        "eventTeam": ["MTL"],
                        "homeTeam": ["MTL"],
                        "awayTeam": ["TOR"],
                        "eventType": ["goal"],
                    }
                ),
                "replay_features": pd.DataFrame(
                    {
                        "gameId": [2023020001],
                        "eventId": [123],
                        "entity_id": ["p1"],
                        "time_to_goal": [0],
                    }
                ),
            },
        )

        result = build_historical_feature_frame([bundle], include_replay=True)

        assert "score_diff_for" in result.columns
        assert "replay_row_count" in result.columns
        assert result["replay_row_count"].iloc[0] == 1

    def test_build_nhl_pbp_analytics_tables_includes_score_state_toi(self):
        pbp = pd.DataFrame(
            [
                {
                    "Event": "ON", "Per": 1, "elapsedTime": 0, "eventTeam": "MTL",
                    "player1Id": 1, "player1Name": "Ada", "isGoalie": 0,
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 0, "awayScore": 0,
                },
                {
                    "Event": "ON", "Per": 1, "elapsedTime": 0, "eventTeam": "TOR",
                    "player1Id": 2, "player1Name": "Grace", "isGoalie": 0,
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 0, "awayScore": 0,
                },
                {
                    "Event": "GOAL", "Per": 1, "elapsedTime": 10, "eventTeam": "MTL",
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 1, "awayScore": 0,
                },
                {
                    "Event": "GOAL", "Per": 1, "elapsedTime": 20, "eventTeam": "TOR",
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 1, "awayScore": 1,
                },
                {
                    "Event": "OFF", "Per": 1, "elapsedTime": 30, "eventTeam": "MTL",
                    "player1Id": 1, "player1Name": "Ada", "isGoalie": 0,
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 1, "awayScore": 1,
                },
                {
                    "Event": "OFF", "Per": 1, "elapsedTime": 30, "eventTeam": "TOR",
                    "player1Id": 2, "player1Name": "Grace", "isGoalie": 0,
                    "homeTeam": "MTL", "awayTeam": "TOR", "homeScore": 1, "awayScore": 1,
                },
            ]
        )

        result = build_nhl_pbp_analytics_tables(
            pbp,
            focus_team="MTL",
            combo_n_team=1,
            combo_m_opp=0,
            combo_min_toi=0,
        )

        assert isinstance(result, PBPAnalyticsTables)
        assert "toi_by_player_and_strength" in result.tables
        assert "toi_by_player_and_score_state" in result.tables
        assert "team_strength_score_state_aggregates" in result.tables
        assert "score_adjusted_team_strength_aggregates" in result.tables
        score_state = result.toi_by_player_and_score_state
        assert {"player1_id", "player1_name", "event_team", "score_diff", "score_state", "seconds", "minutes"}.issubset(score_state.columns)

        ada_tied = score_state.loc[
            score_state["player1_id"].eq(1) & score_state["score_diff"].eq(0)
        ].iloc[0]
        ada_leading = score_state.loc[
            score_state["player1_id"].eq(1) & score_state["score_diff"].eq(1)
        ].iloc[0]
        grace_trailing = score_state.loc[
            score_state["player1_id"].eq(2) & score_state["score_diff"].eq(-1)
        ].iloc[0]

        assert ada_tied["seconds"] == 20
        assert ada_tied["score_state"] == "tied"
        assert ada_leading["seconds"] == 10
        assert ada_leading["score_state"] == "leading"
        assert grace_trailing["seconds"] == 10
        assert grace_trailing["score_state"] == "trailing"

        team_score_state = result.team_strength_score_state_aggregates
        adjusted = result.score_adjusted_team_strength_aggregates
        assert {"team", "opp", "strength", "score_diff", "score_state", "seconds"}.issubset(team_score_state.columns)
        assert {"team", "opp", "strength", "CF", "CA", "seconds"}.issubset(adjusted.columns)
        validate_table(result.toi_by_strength, "toi_by_strength")
        validate_table(result.toi_by_player_and_strength, "toi_by_player_and_strength")
        validate_table(result.toi_by_player_and_score_state, "toi_by_player_and_score_state")
        validate_table(result.on_ice_stats_by_player_strength, "on_ice_stats_by_player_strength")
        validate_table(result.combo_on_ice_stats, "combo_on_ice_stats")
        validate_table(result.combo_on_ice_stats_both_teams, "combo_on_ice_stats_both_teams")
        validate_table(result.team_strength_aggregates, "team_strength_aggregates")
        validate_table(result.team_strength_score_state_aggregates, "team_strength_score_state_aggregates")
        validate_table(result.score_adjusted_team_strength_aggregates, "score_adjusted_team_strength_aggregates")

    def test_build_nhl_pbp_analytics_tables_accepts_canonical_event_columns(self):
        pbp = pd.DataFrame(
            [
                {
                    "eventType": "on",
                    "period": 1,
                    "elapsedTime": 0,
                    "eventTeam": "MTL",
                    "player1Id": 1,
                    "player1Name": "Ada",
                    "isGoalie": 0,
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 0,
                    "awayScore": 0,
                    "gameStrength": "5v5",
                },
                {
                    "eventType": "on",
                    "period": 1,
                    "elapsedTime": 0,
                    "eventTeam": "TOR",
                    "player1Id": 2,
                    "player1Name": "Grace",
                    "isGoalie": 0,
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 0,
                    "awayScore": 0,
                    "gameStrength": "5v5",
                },
                {
                    "eventType": "goal",
                    "period": 1,
                    "elapsedTime": 10,
                    "eventTeam": "MTL",
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 1,
                    "awayScore": 0,
                    "score_diff_for": 1,
                    "score_state": "leading",
                    "gameStrength": "5v5",
                },
                {
                    "eventType": "off",
                    "period": 1,
                    "elapsedTime": 20,
                    "eventTeam": "MTL",
                    "player1Id": 1,
                    "player1Name": "Ada",
                    "isGoalie": 0,
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 1,
                    "awayScore": 0,
                    "gameStrength": "5v5",
                },
                {
                    "eventType": "off",
                    "period": 1,
                    "elapsedTime": 20,
                    "eventTeam": "TOR",
                    "player1Id": 2,
                    "player1Name": "Grace",
                    "isGoalie": 0,
                    "homeTeam": "MTL",
                    "awayTeam": "TOR",
                    "homeScore": 1,
                    "awayScore": 0,
                    "gameStrength": "5v5",
                },
            ]
        )

        result = build_nhl_pbp_analytics_tables(
            pbp,
            focus_team="MTL",
            combo_n_team=1,
            combo_m_opp=0,
            combo_min_toi=0,
        )

        assert not result.toi_by_strength.empty
        assert not result.toi_by_player_and_strength.empty
        assert not result.team_strength_aggregates.empty

    def test_build_historical_nhl_pbp_analytics_tables_aggregates_across_games(self):
        table_one = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame({"game_id": [1], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_strength=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_score_state=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "score_diff": [0], "score_state": ["tied"], "seconds": [400], "minutes": [6.666667]}),
            on_ice_stats_by_player_strength=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8], "GF": [1], "GA": [0]}),
            combo_on_ice_stats=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            combo_on_ice_stats_both_teams=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_score_state_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "score_diff": [0], "score_state": ["tied"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            score_adjusted_team_strength_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12.0], "CA": [8.0]}),
        )
        table_two = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame({"game_id": [2], "strength": ["5v5"], "seconds": [300], "minutes": [5.0]}),
            toi_by_player_and_strength=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0]}),
            toi_by_player_and_score_state=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "score_diff": [0], "score_state": ["tied"], "seconds": [300], "minutes": [5.0]}),
            on_ice_stats_by_player_strength=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0], "CF": [4], "CA": [5], "GF": [0], "GA": [1]}),
            combo_on_ice_stats=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0], "CF": [4], "CA": [5]}),
            combo_on_ice_stats_both_teams=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0], "CF": [4], "CA": [5]}),
            team_strength_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0], "CF": [4], "CA": [5]}),
            team_strength_score_state_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "score_diff": [0], "score_state": ["tied"], "seconds": [300], "minutes": [5.0], "CF": [4], "CA": [5]}),
            score_adjusted_team_strength_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "seconds": [300], "minutes": [5.0], "CF": [4.0], "CA": [5.0]}),
        )

        result = build_historical_nhl_pbp_analytics_tables([table_one, table_two])

        assert isinstance(result, HistoricalPBPAnalyticsTables)
        player_strength = result.toi_by_player_and_strength
        ada = player_strength.loc[player_strength["player1_id"].eq(10)].iloc[0]
        assert ada["seconds"] == 900
        assert ada["games_played"] == 2

        score_state = result.toi_by_player_and_score_state.loc[
            result.toi_by_player_and_score_state["player1_id"].eq(10)
        ].iloc[0]
        assert score_state["seconds"] == 700
        assert score_state["games_played"] == 2
        assert "team_strength_score_state_aggregates" in result.tables
        assert "score_adjusted_team_strength_aggregates" in result.tables
        validate_table(result.team_strength_score_state_aggregates, "team_strength_score_state_aggregates")
        validate_table(result.score_adjusted_team_strength_aggregates, "score_adjusted_team_strength_aggregates")

    def test_build_training_dataset_returns_manifest_and_target(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001, 2023020001],
                        "eventId": [123, 124],
                        "period": [2, 2],
                        "timeInPeriod": ["10:00", "09:00"],
                        "timeRemaining": ["10:00", "11:00"],
                        "homeScore": [2, 2],
                        "awayScore": [1, 1],
                        "eventTeam": ["MTL", "TOR"],
                        "homeTeam": ["MTL", "MTL"],
                        "awayTeam": ["TOR", "TOR"],
                        "eventType": ["goal", "shot-on-goal"],
                    }
                ),
            },
        )

        training = build_training_dataset([bundle], feature_sets=["event"], target="is_goal_event")

        assert training.features.shape[0] == 2
        assert training.target.tolist() == [1, 0]
        assert training.manifest["target"]["name"] == "is_goal_event"
        assert training.manifest["feature_sets"][0]["name"] == "event"
        assert training.manifest["artifact_type"] == "training_dataset"

    @pytest.mark.requires_pyarrow
    @pytest.mark.parametrize(
        "feature_sets",
        [
            ["event", "score_state"],
            ["historical", "score_state"],
            ["replay", "event", "score_state"],
        ],
    )
    def test_training_preserves_rows_with_missing_or_duplicate_event_ids(self, tmp_path, feature_sets):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001] * 4,
                        "eventId": [None, None, 10, 10],
                        "eventType": ["on", "off", "penalty", "goal"],
                        "period": [1] * 4,
                        "homeScore": [0, 1, 1, 2],
                        "awayScore": [0] * 4,
                        "eventTeam": ["MTL"] * 4,
                        "homeTeam": ["MTL"] * 4,
                        "awayTeam": ["TOR"] * 4,
                        "duration": ["01:14", "00:20", 2.0, None],
                    }
                ),
                "replay_tracking": pd.DataFrame(
                    {
                        "game_id": [2023020001, 2023020001],
                        "event_id": [None, 10],
                        "entity_id": ["unknown", "p1"],
                        "is_home_team": [1, 1],
                        "time_stamp": [100, 100],
                    }
                ),
            },
        )

        historical = build_historical_feature_frame([bundle], include_replay=True)
        training = build_training_dataset(
            [bundle], feature_sets=feature_sets, include_replay=True, target="is_goal_event",
        )

        assert len(historical) == len(training.features) == len(training.target) == 4
        assert training.target.tolist() == [0, 0, 0, 1]
        assert training.features["shift_duration"].iloc[:2].tolist() == ["01:14", "00:20"]
        assert training.features["duration"].iloc[2] == 2
        if "replay_entity_count" in training.features:
            assert training.features["replay_entity_count"].iloc[:2].isna().all()
            assert training.features["replay_entity_count"].iloc[2:].tolist() == [1, 1]
        loaded = training.from_parquet(training.to_parquet(tmp_path / "training"))
        assert len(loaded.features) == 4
        assert loaded.target.tolist() == [0, 0, 0, 1]
        assert loaded.features["shift_duration"].iloc[0] == "01:14"
        assert loaded.features["duration"].iloc[2] == 2

    def test_feature_and_target_registries_expose_known_builders(self):
        assert "event" in FEATURE_REGISTRY
        assert "historical" in FEATURE_REGISTRY
        assert "replay" in FEATURE_REGISTRY
        assert "is_goal_event" in TARGET_BUILDERS
        assert "is_home_event" in TARGET_BUILDERS
        assert "next_event_is_goal" in TARGET_BUILDERS
        assert "is_rush_attempt" in TARGET_BUILDERS
        assert "score_state_change" in TARGET_BUILDERS

    def test_feature_registry_contains_versioned_specs(self):
        spec = FEATURE_REGISTRY["event"]["spec"]
        assert spec.name == "event"
        assert spec.version == "1"

    @pytest.mark.requires_pyarrow
    def test_training_dataset_can_return_polars_lazy(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001],
                        "eventId": [123],
                        "period": [2],
                        "timeInPeriod": ["10:00"],
                        "timeRemaining": ["10:00"],
                        "homeScore": [2],
                        "awayScore": [1],
                        "eventTeam": ["MTL"],
                        "homeTeam": ["MTL"],
                        "awayTeam": ["TOR"],
                        "eventType": ["goal"],
                    }
                ),
            },
        )

        training = build_training_dataset([bundle], engine="polars_lazy", target="is_home_event")

        assert training.features.collect().height == 1
        assert training.target.to_list() == [1]

    @pytest.mark.requires_pyarrow
    def test_training_dataset_to_parquet_round_trip(self, tmp_path: Path):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001, 2023020001],
                        "eventId": [123, 124],
                        "period": [2, 2],
                        "timeInPeriod": ["10:00", "09:58"],
                        "timeRemaining": ["10:00", "09:58"],
                        "homeScore": [2, 2],
                        "awayScore": [1, 1],
                        "eventTeam": ["MTL", "MTL"],
                        "homeTeam": ["MTL", "MTL"],
                        "awayTeam": ["TOR", "TOR"],
                        "eventType": ["shot-on-goal", "goal"],
                        "previousEvent": ["TAKE", "SHOT"],
                    }
                ),
            },
        )

        training = build_training_dataset(
            [bundle],
            feature_sets=["event", "score_state"],
            target="next_event_is_goal",
        )
        out_dir = training.to_parquet(tmp_path / "training")
        loaded = training.__class__.from_parquet(out_dir)

        assert loaded.features.shape[0] == 2
        assert loaded.target.tolist() == [1, 0]
        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["artifact_type"] == "training_dataset"
        assert manifest["metadata"]["row_count"] == 2

    def test_sequence_targets_build_from_registered_workflow(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001, 2023020001, 2023020001],
                        "eventId": [101, 102, 103],
                        "period": [1, 1, 1],
                        "timeInPeriod": ["10:00", "09:56", "09:40"],
                        "timeRemaining": ["10:00", "09:56", "09:40"],
                        "homeScore": [0, 1, 1],
                        "awayScore": [0, 0, 0],
                        "eventTeam": ["MTL", "MTL", "TOR"],
                        "homeTeam": ["MTL", "MTL", "MTL"],
                        "awayTeam": ["TOR", "TOR", "TOR"],
                        "eventType": ["shot-on-goal", "goal", "takeaway"],
                    }
                ),
            },
        )

        next_goal = build_training_dataset([bundle], feature_sets=["event", "score_state"], target="next_event_is_goal")
        rush = build_training_dataset([bundle], feature_sets=["event", "score_state"], target="is_rush_attempt")
        state_change = build_training_dataset([bundle], feature_sets=["event", "score_state"], target="score_state_change")

        assert next_goal.target.tolist() == [1, 0, 0]
        assert rush.target.tolist() == [0, 0, 0]
        assert state_change.target.tolist() == [1, 0, 0]
