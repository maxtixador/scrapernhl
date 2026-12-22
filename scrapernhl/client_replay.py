"""Replay-oriented helper functions used by the HockeyScraper facade."""

from __future__ import annotations

from typing import Any

import pandas as pd

from .nhl import replay as replay_helpers


def goal_replay_df(
    scraper: Any,
    json_url: str,
    game_id: int | str | None = None,
    roster: pd.DataFrame | list[dict] | None = None,
    **kwargs: Any,
) -> pd.DataFrame:
    frames = scraper.goal_replay(json_url)
    return replay_helpers.goal_replay_df(
        json_url=json_url,
        frames=frames,
        get_game_data=scraper.get_game_data,
        game_id=game_id,
        roster=roster,
        **kwargs,
    )


def goal_replay_with_pbp(
    scraper: Any,
    json_url: str,
    game_id: int | str | None = None,
    pbp: pd.DataFrame | None = None,
    pbp_columns: list[str] | None = None,
    roster: pd.DataFrame | list[dict] | None = None,
    **kwargs: Any,
) -> pd.DataFrame:
    tracking_df = scraper.goal_replay_df(json_url, game_id=game_id, roster=roster, **kwargs)
    return replay_helpers.goal_replay_with_pbp(
        json_url=json_url,
        tracking_df=tracking_df,
        game_id=game_id,
        play_by_play=scraper.play_by_play,
        pbp=pbp,
        pbp_columns=pbp_columns,
    )


def goal_replay_summary(
    scraper: Any,
    json_url: str,
    game_id: int | str | None = None,
    roster: pd.DataFrame | list[dict] | None = None,
    tracking_df: pd.DataFrame | None = None,
    pbp: pd.DataFrame | None = None,
    **kwargs: Any,
) -> pd.DataFrame:
    if tracking_df is None:
        tracking_df = scraper.goal_replay_df(json_url, game_id=game_id, roster=roster, **kwargs)
    return replay_helpers.goal_replay_summary(
        json_url=json_url,
        tracking_df=tracking_df,
        game_id=game_id,
        play_by_play=scraper.play_by_play,
        pbp=pbp,
    )


def goal_replay_features(
    scraper: Any,
    json_url: str,
    game_id: int | str | None = None,
    roster: pd.DataFrame | list[dict] | None = None,
    tracking_df: pd.DataFrame | None = None,
    **kwargs: Any,
) -> pd.DataFrame:
    if tracking_df is None:
        tracking_df = scraper.goal_replay_df(json_url, game_id=game_id, roster=roster, **kwargs)
    return replay_helpers.goal_replay_features(tracking_df=tracking_df)
