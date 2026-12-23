"""Contracts for converting list-based on-ice data."""

import pandas as pd

from scrapernhl.nhl.on_ice import build_on_ice_long, build_on_ice_wide


def test_on_ice_long_preserves_side_slot_and_missing_names():
    frame = pd.DataFrame([{
        "gameId": 2023020001,
        "elapsedTime": 30,
        "home_on_id": [10, 20],
        "home_on_full_name": ["Home One"],
        "away_on_id": "[30]",
        "away_on_full_name": "['Away One']",
    }])

    result = build_on_ice_long(frame)

    assert result[["team_side", "slot_index", "player_id"]].to_dict("records") == [
        {"team_side": "home", "slot_index": 1, "player_id": 10},
        {"team_side": "home", "slot_index": 2, "player_id": 20},
        {"team_side": "away", "slot_index": 1, "player_id": 30},
    ]
    assert result["player_name"].iloc[[0, 2]].tolist() == ["Home One", "Away One"]
    assert pd.isna(result["player_name"].iloc[1])
    assert result["gameId"].tolist() == [2023020001] * 3


def test_on_ice_wide_separates_goalies_and_preserves_input():
    frame = pd.DataFrame([{
        "home_on_id": [10, 99, 20],
        "home_on_full_name": ["One", "Goalie", "Two"],
        "homeGoalie_on_id": [99],
        "homeGoalie_on_full_name": ["Goalie"],
        "away_on_id": [30],
        "away_on_full_name": ["Away"],
    }], index=[7])

    result = build_on_ice_wide(frame, max_skaters=2, drop_list_cols=True)

    assert result.index.tolist() == [7]
    assert result.loc[7, ["home_skater_id_1", "home_skater_id_2"]].tolist() == [10, 20]
    assert result.loc[7, "home_goalie_id"] == 99
    assert result.loc[7, "home_goalie_name"] == "Goalie"
    assert pd.isna(result.loc[7, "away_skater_id_2"])
    assert "home_on_id" not in result.columns
    assert frame.loc[7, "home_on_id"] == [10, 99, 20]
