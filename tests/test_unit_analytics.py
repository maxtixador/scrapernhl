"""Unit tests for public NHL analytics helpers."""

from __future__ import annotations

import pandas as pd
import pytest

from scrapernhl.nhl.analytics import (
    analyze_shooting_patterns,
    calculate_corsi,
    calculate_score_effects,
    calculate_team_stats_summary,
)


class TestCanonicalPbpAnalytics:
    def test_calculate_corsi_accepts_canonical_event_columns(self):
        pbp = pd.DataFrame(
            {
                "eventType": ["shot-on-goal", "missed-shot", "blocked-shot", "goal", "hit"],
                "eventTeam": ["MTL", "MTL", "TOR", "MTL", "TOR"],
            }
        )

        result = calculate_corsi(pbp, team="MTL")

        assert result["corsi_for"] == 3
        assert result["corsi_against"] == 1

    def test_team_stats_summary_accepts_canonical_event_columns(self):
        pbp = pd.DataFrame(
            {
                "eventType": ["goal", "shot-on-goal", "hit", "giveaway", "faceoff", "penalty"],
                "eventTeam": ["MTL", "MTL", "MTL", "TOR", "MTL", "TOR"],
            }
        )

        result = calculate_team_stats_summary(pbp, team="MTL", include_advanced=False)

        assert result["goals"] == 1
        assert result["shots"] == 1
        assert result["hits"] == 1
        assert result["faceoff_wins"] == 1

    def test_analyze_shooting_patterns_accepts_clean_shot_columns(self):
        pbp = pd.DataFrame(
            {
                "eventType": ["shot-on-goal", "goal", "missed-shot", "hit"],
                "eventXCoord": [75.0, 82.0, 45.0, 0.0],
                "eventYCoord": [5.0, -3.0, 20.0, 0.0],
            }
        )

        result = analyze_shooting_patterns(pbp, x_col="eventXCoord", y_col="eventYCoord")

        assert not result.empty
        assert {"distance_range", "total_shots", "goals", "shooting_percentage"}.issubset(result.columns)
        assert result["total_shots"].sum() == 3

    def test_calculate_score_effects_accepts_canonical_score_diff_column(self):
        pbp = pd.DataFrame(
            {
                "eventType": ["shot-on-goal", "goal", "missed-shot", "blocked-shot"],
                "eventTeam": ["MTL", "MTL", "TOR", "TOR"],
                "score_diff_for": [0, 1, -1, -2],
            }
        )

        result = calculate_score_effects(pbp, team="MTL")

        assert "tied" in result
        assert "up_one" in result
        assert "trailing" in result


def test_legacy_xg_uses_unified_shot_geometry():
    from scrapernhl.nhl.legacy_metrics import engineer_xg_features

    pbp = pd.DataFrame({
        "game_id": [1], "event": ["shot"], "game_seconds": [300],
        "shot_distance_ft": [25.0], "shot_angle_deg": [15.0],
    })
    with pytest.warns(DeprecationWarning):
        result = engineer_xg_features(pbp)
    assert result["Event"].iloc[0] == "SHOT"
    assert result["distanceFromGoal"].iloc[0] == 25.0
    assert result["angle_signed"].iloc[0] == 15.0


def test_legacy_xg_predicts_with_packaged_model():
    pytest.importorskip("xgboost")
    from scrapernhl.nhl.legacy_metrics import engineer_xg_features, predict_xg_for_pbp

    pbp = pd.DataFrame({
        "game_id": [1, 1], "event": ["shot", "faceoff"], "game_seconds": [300, 301],
        "shot_distance_ft": [25.0, None], "shot_angle_deg": [15.0, None],
    })
    with pytest.warns(DeprecationWarning):
        features = engineer_xg_features(pbp)
    with pytest.warns(DeprecationWarning):
        result = predict_xg_for_pbp(features)
    assert 0 <= result["xG"].iloc[0] <= 1
    assert pd.isna(result["xG"].iloc[1])
    with pytest.warns(DeprecationWarning):
        empty_result = predict_xg_for_pbp(features.iloc[1:])
    assert empty_result["xG"].isna().all()
