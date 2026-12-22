"""Replay-specific NHL helpers for notebook and modeling workflows."""

from __future__ import annotations

from typing import Any

import pandas as pd

from scrapernhl.features import build_replay_feature_frame
from scrapernhl.transform import join_tracking_with_pbp, summarize_tracking_df, tracking_dict_to_df


def extract_goal_replay_game_id(json_url: str) -> str | None:
    parts = json_url.rstrip("/").split("/")
    if len(parts) >= 2 and parts[-2].isdigit():
        return parts[-2]
    return None


def extract_goal_replay_event_id(json_url: str) -> str | None:
    parts = json_url.rstrip("/").split("/")
    if not parts:
        return None
    event_part = parts[-1]
    if event_part.startswith("ev") and event_part.endswith(".json"):
        return event_part.removeprefix("ev").removesuffix(".json")
    return None


def build_goal_replay_event_context(json_url: str, game_data: dict[str, Any]) -> dict[str, Any] | None:
    plays = game_data.get("plays", [])
    if not isinstance(plays, list):
        return None

    event_id = extract_goal_replay_event_id(json_url)
    matched_play = next(
        (
            play for play in plays
            if isinstance(play, dict)
            and (
                play.get("pptReplayUrl") == json_url
                or (event_id is not None and str(play.get("eventId")) == event_id)
                or (event_id is not None and str(play.get("sortOrder")) == event_id)
            )
        ),
        None,
    )
    if matched_play is None:
        return None

    details = matched_play.get("details", {}) if isinstance(matched_play.get("details"), dict) else {}
    period_descriptor = matched_play.get("periodDescriptor", {}) if isinstance(matched_play.get("periodDescriptor"), dict) else {}
    context = {
        "goalReplayUrl": json_url,
        "goalReplayEventId": event_id,
        "eventId": matched_play.get("eventId"),
        "eventType": matched_play.get("typeDescKey"),
        "period": period_descriptor.get("number"),
        "timeInPeriod": matched_play.get("timeInPeriod"),
        "timeRemaining": matched_play.get("timeRemaining"),
        "eventTeamId": matched_play.get("eventOwnerTeamId"),
        "homeTeamDefendingSide": matched_play.get("homeTeamDefendingSide"),
        "eventZoneCode": details.get("zoneCode"),
        "eventXCoord": details.get("xCoord"),
        "eventYCoord": details.get("yCoord"),
        "scoringPlayerId": details.get("scoringPlayerId"),
        "shootingPlayerId": details.get("shootingPlayerId"),
        "assist1PlayerId": details.get("assist1PlayerId"),
        "assist2PlayerId": details.get("assist2PlayerId"),
        "goalStrength": details.get("strength"),
        "shotType": details.get("shotType"),
        "isEmptyNet": details.get("emptyNet"),
        "isGameWinningGoal": details.get("gameWinningGoal"),
        "homeScore": matched_play.get("homeScore"),
        "awayScore": matched_play.get("awayScore"),
    }
    return {key: value for key, value in context.items() if value is not None}


def build_goal_replay_game_context(game_data: dict[str, Any]) -> dict[str, Any]:
    context = {
        "gameId": game_data.get("id"),
        "gameDate": game_data.get("gameDate"),
        "gameType": game_data.get("gameType"),
        "startTimeUTC": game_data.get("startTimeUTC"),
        "venue": (game_data.get("venue") or {}).get("default"),
        "venueLocation": (game_data.get("venueLocation") or {}).get("default"),
        "homeTeamId": (game_data.get("homeTeam") or {}).get("id"),
        "homeTeam": (game_data.get("homeTeam") or {}).get("abbrev"),
        "awayTeamId": (game_data.get("awayTeam") or {}).get("id"),
        "awayTeam": (game_data.get("awayTeam") or {}).get("abbrev"),
    }
    return {key: value for key, value in context.items() if value is not None}


def resolve_goal_replay_game_data_and_roster(
    *,
    json_url: str,
    get_game_data: Any,
    game_id: int | str | None = None,
    roster: pd.DataFrame | list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, pd.DataFrame | list[dict[str, Any]] | None]:
    game_data: dict[str, Any] | None = None
    inferred_game_id = game_id or extract_goal_replay_game_id(json_url)

    if roster is None and inferred_game_id is not None:
        game_data = get_game_data(inferred_game_id)
        if game_data is not None:
            roster = game_data.get("rosterSpots", [])

    if game_data is None and inferred_game_id is not None:
        game_data = get_game_data(inferred_game_id)

    return game_data, roster


def goal_replay_df(
    *,
    json_url: str,
    frames: list[dict[str, Any]],
    get_game_data: Any,
    game_id: int | str | None = None,
    roster: pd.DataFrame | list[dict[str, Any]] | None = None,
    **kwargs: Any,
) -> pd.DataFrame:
    game_data, roster = resolve_goal_replay_game_data_and_roster(
        json_url=json_url,
        get_game_data=get_game_data,
        game_id=game_id,
        roster=roster,
    )
    event_context = build_goal_replay_event_context(json_url, game_data) if game_data else None
    game_context = build_goal_replay_game_context(game_data) if game_data else None
    return tracking_dict_to_df(
        frames,
        roster=roster,
        event_context=event_context,
        game_context=game_context,
        **kwargs,
    )


def goal_replay_with_pbp(
    *,
    json_url: str,
    tracking_df: pd.DataFrame,
    game_id: int | str | None = None,
    play_by_play: Any,
    pbp: pd.DataFrame | None = None,
    pbp_columns: list[str] | None = None,
) -> pd.DataFrame:
    if pbp is None:
        resolved_game_id = game_id or extract_goal_replay_game_id(json_url)
        if resolved_game_id is None:
            raise ValueError("game_id is required when it cannot be inferred from the replay URL")
        pbp = play_by_play(resolved_game_id)
    return join_tracking_with_pbp(tracking_df, pbp, columns=pbp_columns)


def goal_replay_summary(
    *,
    json_url: str,
    tracking_df: pd.DataFrame,
    game_id: int | str | None = None,
    play_by_play: Any,
    pbp: pd.DataFrame | None = None,
) -> pd.DataFrame:
    pbp_cols_needed = ["eventId", "period", "timeInPeriod", "game_seconds"]
    missing_pbp_cols = [c for c in pbp_cols_needed if c not in tracking_df.columns]
    if missing_pbp_cols and "eventId" in tracking_df.columns:
        if pbp is None:
            resolved_game_id = game_id or extract_goal_replay_game_id(json_url)
            if resolved_game_id is not None:
                pbp = play_by_play(resolved_game_id)
        if pbp is not None:
            tracking_df = join_tracking_with_pbp(
                tracking_df,
                pbp,
                columns=[c for c in pbp_cols_needed if c in pbp.columns],
            )
    return summarize_tracking_df(tracking_df)


def goal_replay_features(*, tracking_df: pd.DataFrame) -> pd.DataFrame:
    return build_replay_feature_frame(tracking_df)

