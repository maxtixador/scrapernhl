"""Shift-event shaping and strength helpers for the NHL pipeline."""

from __future__ import annotations

import numpy as np
import pandas as pd


def build_shifts_events(shifts: pd.DataFrame) -> pd.DataFrame:
    """Convert parsed shifts into ON/OFF event rows used by the NHL pipeline."""
    names_cols = [c for c in shifts.columns if c.startswith("firstName.") or c.startswith("lastName.")]
    drops = ["start_time_elapsed_game", "end_time_elapsed_game", *names_cols]
    shifts = shifts.drop(columns=[c for c in drops if c in shifts.columns])

    on_cols = {
        "start_time_in_period_seconds": "timeInPeriodSec",
        "start_time_remaining_seconds": "timeRemainingSec",
        "start_time_remaining": "timeRemaining",
        "start_time_in_period": "timeInPeriod",
        "elapsed_time_start": "elapsedTime",
    }
    off_cols = {
        "end_time_in_period_seconds": "timeInPeriodSec",
        "end_time_remaining_seconds": "timeRemainingSec",
        "end_time_remaining": "timeRemaining",
        "end_time_in_period": "timeInPeriod",
        "elapsed_time_end": "elapsedTime",
    }
    on_df = shifts.rename(columns=on_cols).assign(Event="ON")
    on_df["Time"] = on_df["timeInPeriod"]
    off_df = shifts.rename(columns=off_cols).assign(Event="OFF")
    off_df["Time"] = off_df["timeInPeriod"]

    shared = {
        "period_number": "Per",
        "teamId": "eventOwnerTeamId",
        "playerId": "player1Id",
        "fullName": "player1Name",
    }
    df = pd.concat([on_df, off_df], ignore_index=True).rename(columns=shared)
    drops2 = [
        "start_time_remaining",
        "end_time_in_period",
        "end_time_remaining",
        "end_time_in_period_seconds",
        "end_time_remaining_seconds",
        "elapsed_time_end",
        "start_time_in_period_seconds",
        "start_time_remaining_seconds",
        "elapsed_time_start",
        "start_time_in_period",
    ]
    df = df.drop(columns=[c for c in drops2 if c in df.columns])

    if "eventOwnerTeamId" in df.columns:
        df["teamId"] = df["eventOwnerTeamId"]
    elif "teamId" in shifts.columns:
        df["teamId"] = shifts["teamId"]
    else:
        df["teamId"] = pd.NA

    if "positionCode" in df.columns:
        df["isGoalie"] = (df["positionCode"] == "G").astype(int)
    else:
        df["isGoalie"] = 0

    if "isHome" in df.columns:
        df["isHome"] = df["isHome"].astype(int)
    else:
        df["isHome"] = 0

    if "eventTeam" not in df.columns or df["eventTeam"].isna().all():
        df["eventTeam"] = df["teamId"]

    if "period" not in df.columns or df["period"].isna().all():
        if "Per" in df.columns:
            df["period"] = df["Per"]
        else:
            df["period"] = 1

    required_cols = [
        "player1Id",
        "player1Name",
        "isHome",
        "teamId",
        "eventTeam",
        "elapsedTime",
        "Event",
        "isGoalie",
        "period",
    ]
    for col in required_cols:
        if col not in df.columns:
            df[col] = pd.NA

    return df


def add_strengths_to_shifts_events(
    shifts_events: pd.DataFrame,
    strengths_df: pd.DataFrame,
) -> pd.DataFrame:
    """Add team-perspective strength labels to ON/OFF shift events."""
    shifts_events = shifts_events.copy()
    shifts_events["elapsedTime"] = pd.to_numeric(shifts_events["elapsedTime"], errors="coerce").astype("Int64")

    is_home = shifts_events.get("isHome", pd.Series(1, index=shifts_events.index))
    is_home = pd.to_numeric(is_home, errors="coerce").fillna(1).astype(int) == 1

    str_home = strengths_df["team_str_home"]
    str_away = strengths_df["team_str_away"] if "team_str_away" in strengths_df.columns else (
        strengths_df["away_strength"].astype(str).str.rstrip("*")
        + "v"
        + strengths_df["home_strength"].astype(str).str.rstrip("*")
    )
    det_home = strengths_df["home_strength"].astype(str) + "v" + strengths_df["away_strength"].astype(str)
    det_away = strengths_df["away_strength"].astype(str) + "v" + strengths_df["home_strength"].astype(str)

    elapsed = shifts_events["elapsedTime"]
    shifts_events["gameStrength"] = elapsed.map(str_home).where(is_home, elapsed.map(str_away))
    shifts_events["detailedGameStrength"] = elapsed.map(det_home).where(is_home, elapsed.map(det_away))
    return shifts_events


def build_strength_segments_from_shifts(shifts: pd.DataFrame) -> pd.DataFrame:
    """Compute piecewise-constant skater/goalie strength segments from shifts."""
    if shifts.empty:
        return pd.DataFrame(
            columns=[
                "t_start",
                "t_end",
                "home_skaters",
                "away_skaters",
                "home_goalie",
                "away_goalie",
                "pulled_home",
                "pulled_away",
            ]
        )

    req = shifts.copy()
    for c in ("elapsed_time_start", "elapsed_time_end"):
        req[c] = pd.to_numeric(req[c], errors="coerce")
    req = req.dropna(subset=["elapsed_time_start", "elapsed_time_end"])

    position_code = req["positionCode"] if "positionCode" in req.columns else pd.Series("", index=req.index)
    is_goalie_flag = req["isGoalie"] if "isGoalie" in req.columns else pd.Series(0, index=req.index)
    req["is_goalie"] = (
        position_code.eq("G")
        | pd.to_numeric(is_goalie_flag, errors="coerce").fillna(0).eq(1)
    ).astype(bool)

    start = req["elapsed_time_start"].astype(int)
    end = req["elapsed_time_end"].astype(int)
    valid = end.gt(start)
    if not valid.any():
        return pd.DataFrame(
            columns=[
                "t_start",
                "t_end",
                "home_skaters",
                "away_skaters",
                "home_goalie",
                "away_goalie",
                "pulled_home",
                "pulled_away",
            ]
        )
    req = req.loc[valid].copy()
    start = start.loc[valid].to_numpy(dtype=int)
    end = end.loc[valid].to_numpy(dtype=int)
    is_home_series = req["isHome"] if "isHome" in req.columns else pd.Series(0, index=req.index)
    is_home = pd.to_numeric(is_home_series, errors="coerce").fillna(0).astype(int).eq(1).to_numpy()
    is_goalie = req["is_goalie"].to_numpy(dtype=bool)

    keys = np.where(
        is_home,
        np.where(is_goalie, "home_goalie", "home_skaters"),
        np.where(is_goalie, "away_goalie", "away_skaters"),
    )
    change_rows = pd.DataFrame(
        {
            "time": np.concatenate([start, end]),
            "key": np.concatenate([keys, keys]),
            "delta": np.concatenate(
                [
                    np.ones(len(start), dtype=np.int16),
                    -np.ones(len(end), dtype=np.int16),
                ]
            ),
        }
    )
    changes = (
        change_rows.groupby(["time", "key"], sort=False, observed=True)["delta"]
        .sum()
        .unstack(fill_value=0)
        .reindex(columns=["home_skaters", "away_skaters", "home_goalie", "away_goalie"], fill_value=0)
        .sort_index()
    )
    if len(changes.index) < 2:
        return pd.DataFrame(
            columns=[
                "t_start",
                "t_end",
                "home_skaters",
                "away_skaters",
                "home_goalie",
                "away_goalie",
                "pulled_home",
                "pulled_away",
            ]
        )

    counts = changes.cumsum().iloc[:-1].copy()
    counts.insert(0, "t_start", changes.index[:-1].astype(int))
    counts.insert(1, "t_end", changes.index[1:].astype(int))
    counts = counts.rename_axis(columns=None).reset_index(drop=True)
    counts["pulled_home"] = counts["home_goalie"].eq(0).astype(int)
    counts["pulled_away"] = counts["away_goalie"].eq(0).astype(int)
    return counts


def strengths_by_second_from_segments(segments: pd.DataFrame) -> pd.DataFrame:
    """Expand compact strength segments to a per-second lookup frame."""
    if segments.empty:
        return pd.DataFrame(columns=["team_str_home", "team_str_away", "home_strength", "away_strength"]).astype({})

    starts = pd.to_numeric(segments["t_start"], errors="coerce").fillna(0).astype(int).to_numpy()
    ends = pd.to_numeric(segments["t_end"], errors="coerce").fillna(0).astype(int).to_numpy()
    durations = np.clip(ends - starts, a_min=0, a_max=None)
    valid = durations > 0
    if not valid.any():
        return pd.DataFrame(columns=["team_str_home", "team_str_away", "home_strength", "away_strength"]).astype({})

    starts = starts[valid]
    durations = durations[valid]
    seg = segments.loc[valid].reset_index(drop=True)
    group_offsets = np.arange(durations.sum(), dtype=int) - np.repeat(
        np.cumsum(np.r_[0, durations[:-1]]),
        durations,
    )
    elapsed = np.repeat(starts, durations) + group_offsets

    home = pd.to_numeric(seg["home_skaters"], errors="coerce").fillna(0).astype(int).astype(str)
    away = pd.to_numeric(seg["away_skaters"], errors="coerce").fillna(0).astype(int).astype(str)
    home_s = home + np.where(seg["pulled_home"].astype(bool), "*", "")
    away_s = away + np.where(seg["pulled_away"].astype(bool), "*", "")

    out = pd.DataFrame(
        {
            "elapsedTime": elapsed,
            "team_str_home": np.repeat((home + "v" + away).to_numpy(), durations),
            "team_str_away": np.repeat((away + "v" + home).to_numpy(), durations),
            "home_strength": np.repeat(home_s.to_numpy(), durations),
            "away_strength": np.repeat(away_s.to_numpy(), durations),
        }
    )
    return out.set_index("elapsedTime").sort_index()
