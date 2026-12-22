"""Unit tests for scrapernhl.dataset."""

import json
from pathlib import Path

import pandas as pd
import polars as pl
import pytest

from scrapernhl.dataset import (
    GameBundle,
    build_dataset_manifest,
    build_historical_table,
    validate_table,
)
from scrapernhl.schema import TABLE_SCHEMAS, normalize_public_table, validate_public_table


class TestGameBundle:
    def test_table_names_and_table_access(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame({"eventId": [1]}),
                "shifts": pd.DataFrame({"playerId": [10]}),
            },
            metadata={"source": "unit-test"},
        )

        assert bundle.table_names == ["pbp", "shifts"]
        assert bundle.table("pbp")["event_id"].tolist() == [1]

    @pytest.mark.requires_pyarrow
    def test_to_parquet_and_from_parquet_round_trip(self, tmp_path: Path):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "playByPlay": pd.DataFrame({"eventId": [1], "homeTeam": ["MTL"]}),
                "rosterSpots": pd.DataFrame({"playerId": [10], "fullName": ["Ada Lovelace"]}),
            },
            metadata={"source": "unit-test", "schema_version": "1"},
        )

        out_dir = tmp_path / "bundle"
        bundle.to_parquet(out_dir, column_style="snake_case")
        loaded = GameBundle.from_parquet(out_dir)

        assert loaded.league == "nhl"
        assert loaded.game_id == "2023020001"
        assert loaded.metadata["schema_version"] == "1"
        assert loaded.table("playByPlay").columns.tolist() == ["event_id", "home_team"]
        assert loaded.table("rosterSpots").columns.tolist() == ["player_id", "full_name"]

    @pytest.mark.requires_pyarrow
    def test_pbp_shift_and_penalty_durations_round_trip(self, tmp_path: Path):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001, 2023020001],
                        "eventType": ["on", "penalty"],
                        "duration": ["01:14", 2.0],
                    }
                )
            },
        )

        assert bundle.table("pbp")["shift_duration"].iloc[0] == "01:14"
        assert bundle.table("pbp")["duration"].iloc[1] == 2
        assert bundle.to_polars("pbp").height == 2
        assert build_historical_table([bundle], engine="polars").height == 2
        loaded = GameBundle.from_parquet(bundle.to_parquet(tmp_path / "bundle"))
        assert loaded.table("pbp")["shift_duration"].iloc[0] == "01:14"
        assert loaded.table("pbp")["duration"].iloc[1] == 2

    def test_known_tables_are_normalized_to_deterministic_dtypes(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame({"gameId": ["2023020001"], "eventId": ["1"], "period": ["1"]}),
                "strengths": pd.DataFrame({"elapsedTime": ["10"]}),
            },
        )

        assert str(bundle.table("pbp")["game_id"].dtype) == "Int64"
        assert str(bundle.table("pbp")["event_id"].dtype) == "Int64"
        assert str(bundle.table("pbp")["period"].dtype) == "Int64"
        assert str(bundle.table("strengths")["elapsed_time"].dtype) == "Int64"

    def test_known_tables_normalize_snake_case_columns_after_round_trip(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "event_id": ["1"],
                        "game_id": ["2023020001"],
                        "event_type": ["goal"],
                        "period": ["2"],
                    }
                )
            },
        )

        result = build_historical_table([bundle], table="pbp")

        assert result.columns.tolist()[:4] == ["game_id", "event_id", "event_type", "period"]
        assert str(result["game_id"].dtype) == "Int64"
        assert str(result["event_id"].dtype) == "Int64"
        assert str(result["period"].dtype) == "Int64"

    def test_public_normalization_does_not_add_all_optional_schema_columns(self):
        df = pd.DataFrame(
            {
                "game_id": [2023020001],
                "event": ["shot-on-goal"],
                "period": ["1"],
                "time_seconds": ["120"],
                "game_seconds": ["120"],
                "league": ["NHL"],
                "scraped_at": ["2026-01-01T00:00:00+00:00"],
            }
        )

        result = normalize_public_table(df, "play_by_play")

        assert "plus_player1_id" not in result.columns
        assert result.columns.tolist()[:5] == [
            "game_id",
            "event",
            "period",
            "time_seconds",
            "game_seconds",
        ]
        assert str(result["period"].dtype) == "Int64"
        assert str(result["time_seconds"].dtype) == "Float64"

    @pytest.mark.requires_pyarrow
    def test_to_polars_returns_polars_frame(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"eventId": [1], "eventType": ["goal"]})},
        )

        result = bundle.to_polars("pbp")

        assert isinstance(result, pl.DataFrame)
        assert result.columns == ["event_id", "event_type"]

    @pytest.mark.requires_pyarrow
    def test_to_polars_can_return_lazyframe(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [1]})},
        )

        result = bundle.to_polars("pbp", lazy=True)

        assert isinstance(result, pl.LazyFrame)

    def test_bundle_manifest_contains_schema_versions(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [1]})},
        )

        manifest = bundle.manifest.to_dict()

        assert manifest["artifact_type"] == "game_bundle"
        assert manifest["schema_versions"]["pbp"] == TABLE_SCHEMAS["pbp"].version

    def test_validate_tables_raises_for_missing_required_schema_columns(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [1]})},
        )

        with pytest.raises(ValueError, match="missing required columns"):
            bundle.validate_tables()

    def test_strict_bundle_rejects_required_period_lost_to_coercion(self):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({
                "game_id": [2023020001], "event_type": ["shot"], "period": ["invalid"]
            })},
        )
        bundle.validate_tables()
        with pytest.raises(ValueError, match="period.*invalid numeric"):
            bundle.validate_tables(strict=True)

    def test_strict_bundle_detects_invalid_optional_numeric_values(self, scrapernhl_caplog):
        frame = pd.DataFrame({
            "game_id": [2023020001, 2023020001],
            "event_type": ["shot", "goal"],
            "period": [1, 1],
            "home_score": [None, "invalid"],
        })
        bundle = GameBundle(league="nhl", game_id="2023020001", tables={"pbp": frame})

        assert bundle.table("pbp")["home_score"].iloc[1] == "invalid"
        assert "pbp.home_score contains invalid numeric values" in scrapernhl_caplog.text
        with pytest.raises(ValueError, match="home_score.*invalid numeric"):
            bundle.validate_tables(strict=True)

    def test_strict_bundle_allows_genuine_optional_numeric_nulls(self):
        frame = pd.DataFrame({
            "game_id": [2023020001], "event_type": ["shot"], "period": [1], "home_score": [None],
        })
        bundle = GameBundle(league="nhl", game_id="2023020001", tables={"pbp": frame})

        bundle.validate_tables(strict=True)

    def test_strict_pbp_allows_missing_period_only_for_pregame_events(self):
        frame = pd.DataFrame({
            "game_id": [2023020001] * 4,
            "event_type": ["pregame-start", "pregame-end", "anthem", "shot-on-goal"],
            "period": [None, None, None, 1],
        })
        validate_table(frame, "pbp", strict=True)
        validate_public_table(frame, "game_pbp", strict=True)
        frame.loc[3, "period"] = None
        with pytest.raises(ValueError, match="period.*missing"):
            validate_table(frame, "pbp", strict=True)
        with pytest.raises(ValueError, match="period.*missing"):
            validate_public_table(frame, "game_pbp", strict=True)

    @pytest.mark.parametrize(("column", "value", "message"), [
        ("period", "invalid", "invalid numeric"),
        ("period", 0, "positive"),
        ("event_id", -1, "positive"),
        ("home_score", -1, "nonnegative"),
    ])
    def test_strict_pbp_rejects_bad_raw_values(self, column, value, message):
        frame = pd.DataFrame({
            "game_id": [2023020001], "event_type": ["shot"], "period": [1],
            "event_id": [1], "home_score": [0],
        })
        frame[column] = value
        with pytest.raises(ValueError, match=message):
            validate_table(frame, "pbp", strict=True)

    @pytest.mark.parametrize(("column", "value"), [
        ("time_seconds", -1), ("time_seconds", 1201), ("score_home", -1),
    ])
    def test_strict_public_pbp_checks_timing_and_score(self, column, value):
        frame = pd.DataFrame({
            "game_id": [2023020001], "event": ["shot"], "period": [1],
            "time_seconds": [300], "game_seconds": [300], "score_home": [0],
            "league": ["NHL"], "scraped_at": ["2026-01-01"],
        })
        frame[column] = value
        with pytest.raises(ValueError):
            validate_public_table(frame, "play_by_play", strict=True)

    def test_strict_quality_accepts_valid_frozen_bundle_fixture(self):
        payload = json.loads(
            (Path(__file__).parent / "fixtures" / "nhl_bundle_fixture.json").read_text()
        )
        frame = pd.DataFrame(payload["tables"]["pbp"])
        validate_table(frame, "pbp", strict=True)

    def test_strict_quality_rejects_empty_table(self):
        frame = pd.DataFrame(columns=["game_id", "event_type", "period"])
        with pytest.raises(ValueError, match="must not be empty"):
            validate_table(frame, "pbp", strict=True)

    def test_strict_quality_rejects_unknown_schemas(self):
        frame = pd.DataFrame({"value": [1]})
        with pytest.raises(ValueError, match="Unknown table schema"):
            validate_table(frame, "misspelled", strict=True)
        with pytest.raises(ValueError, match="Unknown public table schema"):
            validate_public_table(frame, "misspelled", strict=True)

    def test_strict_pbp_checks_score_difference_for_known_team(self):
        frame = pd.DataFrame({
            "game_id": [2023020001], "event_type": ["goal"], "period": [1],
            "home_score": [2], "away_score": [1], "score_diff_for": [-1],
            "home_team": ["MTL"], "away_team": ["TOR"], "event_team": ["MTL"],
        })
        with pytest.raises(ValueError, match="disagrees with the team scores"):
            validate_table(frame, "pbp", strict=True)
        frame["event_team"] = "TOR"
        validate_table(frame, "pbp", strict=True)

    @pytest.mark.requires_pyarrow
    def test_build_historical_table_can_return_polars(self):
        bundles = [
            GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [10]})}),
            GameBundle(league="nhl", game_id="2", tables={"pbp": pd.DataFrame({"gameId": [2], "eventId": [20]})}),
        ]

        result = build_historical_table(bundles, table="pbp", engine="polars")

        assert isinstance(result, pl.DataFrame)
        assert result.height == 2

    @pytest.mark.requires_pyarrow
    def test_build_historical_table_can_return_lazy_polars(self):
        bundles = [
            GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [10]})}),
        ]

        result = build_historical_table(bundles, table="pbp", engine="polars_lazy")

        assert isinstance(result, pl.LazyFrame)

    @pytest.mark.requires_pyarrow
    @pytest.mark.parametrize("engine", ["polars", "polars_lazy"])
    def test_historical_polars_preserves_nested_values(self, engine):
        bundle = GameBundle(
            league="nhl",
            game_id="1",
            tables={"pbp": pd.DataFrame({
                "gameId": [1, 1],
                "eventId": [1, 2],
                "players": [[1, 2], None],
                "note": ["shot", None],
            })},
        )

        result = build_historical_table([bundle], engine=engine)
        if isinstance(result, pl.LazyFrame):
            result = result.collect()
        assert result["players"].to_list() == [[1, 2], None]
        assert result["note"].to_list() == ["shot", None]

    def test_build_dataset_manifest_collects_game_ids_and_feature_specs(self):
        bundles = [
            GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [10]})}),
            GameBundle(league="nhl", game_id="2", tables={"pbp": pd.DataFrame({"gameId": [2], "eventId": [20]})}),
        ]

        manifest = build_dataset_manifest(
            bundles,
            artifact_type="training_dataset",
            feature_sets=[{"name": "event", "version": "1"}],
            target={"name": "is_goal_event", "version": "1"},
            metadata={"split": "train"},
        )

        payload = manifest.to_dict()

        assert payload["artifact_type"] == "training_dataset"
        assert payload["game_ids"] == ["1", "2"]
        assert payload["feature_sets"][0]["name"] == "event"
        assert payload["metadata"]["split"] == "train"

    @pytest.mark.requires_pyarrow
    def test_to_parquet_persists_manifest_metadata(self, tmp_path: Path):
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [1]})},
        )

        bundle.to_parquet(tmp_path / "bundle")
        payload = json.loads((tmp_path / "bundle" / "bundle.json").read_text(encoding="utf-8"))

        assert payload["artifact_type"] == "game_bundle"
        assert payload["schema_versions"]["pbp"] == TABLE_SCHEMAS["pbp"].version
