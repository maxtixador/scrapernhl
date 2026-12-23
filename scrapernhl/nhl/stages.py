"""Explicit staged NHL bundle assembly helpers."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from scrapernhl.dataset import GameBundle, normalize_table
from scrapernhl.features import build_replay_feature_frame


def fetch_nhl_game_components(
    scraper: Any,
    game_id: int | str,
    add_goal_replay: bool = False,
) -> dict[str, Any]:
    """Fetch the base NHL game components used to assemble a bundle."""
    from scrapernhl.nhl.game_pipeline import _scrape_game_components

    game_id_str = str(game_id)
    pbp, shifts, _rosters, _home, _away, _strengths, game_data = _scrape_game_components(
        game_id_str, add_goal_replay_data=add_goal_replay,
    )
    rosters = normalize_table(pd.json_normalize(game_data.get("rosterSpots", []), sep="."), "rosters")
    return {
        "pbp": normalize_table(pbp, "pbp"),
        "shifts": normalize_table(shifts, "shifts"),
        "game_data": game_data,
        "rosters": rosters,
    }


def derive_nhl_bundle_tables(
    scraper: Any,
    components: dict[str, Any],
    game_id: int | str,
    include_replay_features: bool = False,
) -> dict[str, pd.DataFrame]:
    """Derive bundle tables from fetched NHL components."""
    game_id_str = str(game_id)
    pbp = components["pbp"]
    shifts = components["shifts"]
    tables: dict[str, pd.DataFrame] = {
        "pbp": pbp,
        "shifts": shifts,
        "rosters": components["rosters"],
    }
    matrix = scraper.seconds_matrix(pbp, shifts)
    strengths = scraper.strengths_by_second(matrix)
    tables["matrix"] = matrix
    tables["strengths"] = strengths

    replay_column = next(
        (column for column in ("pptReplayUrl", "ppt_replay_url") if column in pbp.columns),
        None,
    )
    if include_replay_features and replay_column:
        replay_urls = [url for url in pbp[replay_column].dropna().unique().tolist() if isinstance(url, str)]
        if replay_urls:
            tracking_frames = [
                normalize_table(scraper.goal_replay_df(url, game_id=game_id_str), "replay_tracking")
                for url in replay_urls
            ]
            tables["replay_tracking"] = pd.concat(tracking_frames, ignore_index=True)
            tables["replay_features"] = pd.concat(
                [build_replay_feature_frame(frame) for frame in tracking_frames],
                ignore_index=True,
            )

    return tables


def build_nhl_game_bundle(
    scraper: Any,
    game_id: int | str,
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
) -> GameBundle:
    """Build a stable NHL game bundle through explicit fetch and derive stages."""
    components = fetch_nhl_game_components(scraper, game_id, add_goal_replay=add_goal_replay)
    tables = derive_nhl_bundle_tables(
        scraper,
        components,
        game_id=game_id,
        include_replay_features=include_replay_features,
    )
    metadata = {
        "league": "nhl",
        "game_id": str(game_id),
        "schema_version": "1",
        "add_goal_replay": add_goal_replay,
        "stages": ["fetch_nhl_game_components", "derive_nhl_bundle_tables"],
    }
    return GameBundle(league="nhl", game_id=str(game_id), tables=tables, metadata=metadata)


def align_html_and_api_pbp(
    df_html: pd.DataFrame,
    pbp: pd.DataFrame,
    group_merge_index: Any,
    dedup_cols: Any,
) -> pd.DataFrame:
    """Align HTML and API PBP rows by event/time and merge-index."""
    df_html = df_html.copy()
    pbp = pbp.copy()

    df_html["merge_idx"] = group_merge_index(df_html, ["Event", "Per", "Time"])
    mask_api = pbp["html_event"].isin(pbp["html_event"].dropna().unique())
    pbp_merge = pbp.loc[mask_api].copy()
    pbp_merge["Event"] = pbp_merge["html_event"]
    pbp_merge["Per"] = pbp_merge["period"]
    pbp_merge["Time"] = pbp_merge["timeInPeriod"]
    pbp["merge_idx"] = 0
    pbp.loc[mask_api, "merge_idx"] = group_merge_index(pbp_merge, ["Event", "Per", "Time"]).values

    left_on = ["Event", "Per", "Time", "merge_idx"]
    right_on = ["Event", "period", "timeInPeriod", "merge_idx"]
    merged = df_html.merge(pbp, left_on=left_on, right_on=right_on, how="left", suffixes=("", "_api"))
    merged.columns = dedup_cols(merged.columns)
    return merged


def apply_on_ice_mappings(
    df: pd.DataFrame,
    rosters: pd.DataFrame,
    html_meta: dict[str, Any],
    build_lookup: Any,
    map_with_lookup: Any,
) -> pd.DataFrame:
    """Map on-ice sweater numbers to IDs, names, and strength context."""
    df = df.copy()
    home_r = rosters.loc[rosters["isHome"].eq(1)]
    away_r = rosters.loc[rosters["isHome"].eq(0)]
    home_id_lookup = build_lookup(home_r, "playerId")
    away_id_lookup = build_lookup(away_r, "playerId")
    home_name_lookup = build_lookup(home_r, "fullName")
    away_name_lookup = build_lookup(away_r, "fullName")
    home_pos_lookup = build_lookup(home_r, "positionCode") if "positionCode" in home_r.columns else {}
    away_pos_lookup = build_lookup(away_r, "positionCode") if "positionCode" in away_r.columns else {}

    df["home_on_id"] = map_with_lookup(html_meta["home_on_ice"], home_id_lookup)
    df["away_on_id"] = map_with_lookup(html_meta["away_on_ice"], away_id_lookup)
    df["homeGoalie_on_id"] = map_with_lookup(html_meta["home_goalie"], home_id_lookup)
    df["awayGoalie_on_id"] = map_with_lookup(html_meta["away_goalie"], away_id_lookup)
    df["home_on_full_name"] = map_with_lookup(html_meta["home_on_ice"], home_name_lookup)
    df["away_on_full_name"] = map_with_lookup(html_meta["away_on_ice"], away_name_lookup)
    df["homeGoalie_on_full_name"] = map_with_lookup(html_meta["home_goalie"], home_name_lookup)
    df["awayGoalie_on_full_name"] = map_with_lookup(html_meta["away_goalie"], away_name_lookup)
    df["home_on_position"] = map_with_lookup(html_meta["home_on_ice"], home_pos_lookup)
    df["away_on_position"] = map_with_lookup(html_meta["away_on_ice"], away_pos_lookup)
    df["homeGoalie_on_position"] = map_with_lookup(html_meta["home_goalie"], home_pos_lookup)
    df["awayGoalie_on_position"] = map_with_lookup(html_meta["away_goalie"], away_pos_lookup)

    count_cols = {
        "home_on_count": df["home_on_id"].apply(lambda x: len(x) if isinstance(x, list) else 0),
        "away_on_count": df["away_on_id"].apply(lambda x: len(x) if isinstance(x, list) else 0),
        "homeGoalie_on_count": df["homeGoalie_on_id"].apply(lambda x: len(x) if isinstance(x, list) else 0),
        "awayGoalie_on_count": df["awayGoalie_on_id"].apply(lambda x: len(x) if isinstance(x, list) else 0),
    }
    home_goalie_count = count_cols["homeGoalie_on_count"]
    away_goalie_count = count_cols["awayGoalie_on_count"]
    df = df.assign(
        **count_cols,
        n_home_skaters=count_cols["home_on_count"].sub(home_goalie_count.clip(upper=1)),
        n_away_skaters=count_cols["away_on_count"].sub(away_goalie_count.clip(upper=1)),
        pulled_home=home_goalie_count.eq(0).astype("Int8"),
        pulled_away=away_goalie_count.eq(0).astype("Int8"),
    )

    is_home = df["isHome"].astype(bool)
    home_str = df["home_on_count"].astype("Int64").astype("string")
    away_str = df["away_on_count"].astype("Int64").astype("string")
    home_strength = home_str.mask(df["pulled_home"].eq(1), home_str + "*")
    away_strength = away_str.mask(df["pulled_away"].eq(1), away_str + "*")
    game_left = home_str.where(is_home, away_str)
    game_right = away_str.where(is_home, home_str)
    det_left = home_strength.where(is_home, away_strength)
    det_right = away_strength.where(is_home, home_strength)
    m_valid = df["home_on_count"].gt(0) & df["away_on_count"].gt(0)
    df.loc[m_valid, ["home_strength", "away_strength", "gameStrength", "detailedGameStrength"]] = pd.DataFrame(
        {
            "home_strength": home_strength[m_valid],
            "away_strength": away_strength[m_valid],
            "gameStrength": game_left[m_valid].str.cat(game_right[m_valid], sep="v"),
            "detailedGameStrength": det_left[m_valid].str.cat(det_right[m_valid], sep="v"),
        }
    )
    return df


def expand_on_ice_player_columns(df: pd.DataFrame, max_skaters: int = 6) -> pd.DataFrame:
    """Expand on-ice player list columns into individual per-slot columns.

    Produces ``{side}_id_{n}``, ``{side}_fullName_{n}``, ``{side}_position_{n}``
    for n in 1..max_skaters, for both home and away sides.  Source list columns
    are preserved.
    """
    df = df.copy()

    def _extract(series: pd.Series, idx: int) -> pd.Series:
        return series.apply(lambda x: x[idx] if isinstance(x, list) and len(x) > idx else pd.NA)

    for side, id_col, name_col, pos_col in (
        ("home", "home_on_id", "home_on_full_name", "home_on_position"),
        ("away", "away_on_id", "away_on_full_name", "away_on_position"),
    ):
        id_s = df.get(id_col, pd.Series(index=df.index, dtype=object))
        name_s = df.get(name_col, pd.Series(index=df.index, dtype=object))
        pos_s = df.get(pos_col, pd.Series(index=df.index, dtype=object))

        for i in range(1, max_skaters + 1):
            df[f"{side}_id_{i}"] = _extract(id_s, i - 1).astype("Int64")
            df[f"{side}_fullName_{i}"] = _extract(name_s, i - 1)
            df[f"{side}_position_{i}"] = _extract(pos_s, i - 1)

    return df


def apply_player_assignments(df: pd.DataFrame, rosters: pd.DataFrame) -> pd.DataFrame:
    """Populate player1/2/3 IDs and names from event-specific API fields."""
    df = df.copy()
    for c in ("player1Id", "player2Id", "player3Id"):
        if c not in df.columns:
            df[c] = pd.NA
    event_columns: dict[str, list[str | None]] = {
        "faceoff": ["winningPlayerId", "losingPlayerId"],
        "hit": ["hittingPlayerId", "hitteePlayerId"],
        "blocked-shot": ["shootingPlayerId", "blockingPlayerId"],
        "shot-on-goal": ["shootingPlayerId", None],
        "missed-shot": ["shootingPlayerId", None],
        "goal": ["scoringPlayerId", "assist1PlayerId", "assist2PlayerId"],
        "giveaway": ["playerId", None],
        "takeaway": ["playerId", None],
        "penalty": ["committedByPlayerId", "drawnByPlayerId", "servedByPlayerId"],
        "failed-shot-attempt": ["shootingPlayerId", None],
    }
    api_evt = df["api_event"]
    for evt, cols in event_columns.items():
        mask = api_evt.eq(evt)
        if not mask.any():
            continue
        for idx, src in enumerate(cols[:3], start=1):
            if src and src in df.columns:
                df.loc[mask, f"player{idx}Id"] = df.loc[mask, src].to_numpy()

    name_map = rosters.set_index("playerId")["fullName"]
    for idx in (1, 2, 3):
        df[f"player{idx}Id"] = df[f"player{idx}Id"].astype("Int64")
        df[f"player{idx}Name"] = df[f"player{idx}Id"].map(name_map)
    return df


def apply_strength_and_zone_stages(
    df: pd.DataFrame,
    shifts: pd.DataFrame,
    shifts_events: pd.DataFrame,
    game_id: int | str,
    build_strength_segments: Any,
    strengths_by_second_from_segments: Any,
    add_strengths_to_shifts_events: Any,
    add_on_event_shift_start_qualifiers: Any,
    dedup_cols: Any,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Add strength state and ON-event zone qualifiers."""
    df = df.copy()
    shifts_events = shifts_events.copy()
    df.columns = dedup_cols(df.columns)
    shifts_events.columns = dedup_cols(shifts_events.columns)
    segments_df = build_strength_segments(shifts)
    strengths_df = normalize_table(strengths_by_second_from_segments(segments_df), "strengths")
    shifts_events = add_strengths_to_shifts_events(shifts_events, strengths_df)

    if "gameId" not in df.columns:
        df["gameId"] = game_id

    on_events = shifts_events[shifts_events["Event"] == "ON"].copy()
    if len(on_events) > 0:
        on_events["attack_sign"] = on_events["isHome"].map({1: 1, 0: -1})
        on_events_with_zones = add_on_event_shift_start_qualifiers(
            on_events,
            df,
            game_col="gameId",
            period_col="Per",
            start_time_col="timeInPeriodSec",
            pbp_time_col="timeInPeriodSec",
            pbp_type_col="Event",
            pbp_x_col="xCoord",
            pbp_y_col="yCoord",
            attack_sign_col="attack_sign",
        )
        for col in ["shift_start_type", "start_dot", "start_zone"]:
            if col in on_events_with_zones.columns:
                shifts_events.loc[shifts_events["Event"] == "ON", col] = on_events_with_zones[col].values

    return normalize_table(df, "pbp"), shifts_events, strengths_df


def add_attacking_frame_coordinates(df: pd.DataFrame) -> pd.DataFrame:
    """Add team-relative coordinates where offense is always right (positive x).

    Produces two new columns:
    - ``x_off``: xCoord flipped so that positive = event team's offensive end
    - ``y_off``: yCoord in the same frame (y axis is symmetric; no flip needed)

    Uses ``homeTeamDefendingSide`` (per-row from the NHL API) and ``isHome`` to
    determine attack direction for the event team each play.
    """
    df = df.copy()
    if "homeTeamDefendingSide" not in df.columns or "xCoord" not in df.columns:
        return df

    defending = df["homeTeamDefendingSide"].astype(str).str.lower()
    # +1 when home attacks right (home defends left), -1 when home attacks left
    home_attack_sign = np.where(defending == "left", 1.0, np.where(defending == "right", -1.0, np.nan))
    # Event team attack sign flips for away team
    is_home = pd.to_numeric(df.get("isHome", pd.Series(dtype="float64")), errors="coerce").fillna(0)
    event_attack_sign = np.where(is_home == 1, home_attack_sign, -home_attack_sign)

    x = pd.to_numeric(df["xCoord"], errors="coerce").to_numpy(dtype=float, copy=False)
    y = pd.to_numeric(df["yCoord"], errors="coerce").to_numpy(dtype=float, copy=False) if "yCoord" in df.columns else np.full(len(df), np.nan)

    df["x_off"] = pd.array(x * event_attack_sign, dtype="Float64")
    df["y_off"] = pd.array(y * event_attack_sign, dtype="Float64")
    return df


def add_game_pbp_context(df: pd.DataFrame) -> pd.DataFrame:
    """Add notebook-friendly context columns to the final NHL game PBP table.

    These are transparent derived fields, not vendor-model outputs:
    - score/score-state from the event-team perspective
    - previous-event timing and movement context
    - simple rebound and danger flags for shot attempts
    - cleanup/coalescing of temporary assembly columns
    """
    out = df.copy()

    if "teamId" in out.columns and "teamId_" in out.columns:
        mask = out["teamId"].isna() & out["teamId_"].notna()
        out.loc[mask, "teamId"] = out.loc[mask, "teamId_"]
        out = out.drop(columns=["teamId_"])
    elif "teamId_" in out.columns:
        out = out.rename(columns={"teamId_": "teamId"})

    if {"homeScore", "awayScore", "eventTeam", "homeTeam", "awayTeam"}.issubset(out.columns):
        home_score = pd.to_numeric(out["homeScore"], errors="coerce")
        away_score = pd.to_numeric(out["awayScore"], errors="coerce")
        is_home_event = out["eventTeam"].eq(out["homeTeam"])
        is_away_event = out["eventTeam"].eq(out["awayTeam"])
        out["score_diff_for"] = pd.array(
            np.where(
                is_home_event,
                home_score - away_score,
                np.where(is_away_event, away_score - home_score, np.nan),
            ),
            dtype="Float64",
        )
        leading_mask = pd.to_numeric(out["score_diff_for"], errors="coerce").gt(0).fillna(False).to_numpy(dtype=bool)
        trailing_mask = pd.to_numeric(out["score_diff_for"], errors="coerce").lt(0).fillna(False).to_numpy(dtype=bool)
        out["score_state"] = pd.Series(
            np.select(
                [leading_mask, trailing_mask],
                ["leading", "trailing"],
                default="tied",
            ),
            index=out.index,
            dtype="string",
        )

    if "elapsedTime" in out.columns:
        elapsed = pd.to_numeric(out["elapsedTime"], errors="coerce")
        out["seconds_since_last_event"] = pd.array(elapsed.diff(), dtype="Float64")

    if "Event" in out.columns:
        out["previous_event"] = out["Event"].shift(1)
    if "eventTeam" in out.columns:
        out["previous_event_team"] = out["eventTeam"].shift(1)
        out["previous_event_same_team"] = pd.Series(
            out["eventTeam"].eq(out["previous_event_team"]),
            index=out.index,
            dtype="boolean",
        )

    if {"x_off", "y_off"}.issubset(out.columns):
        x_off = pd.to_numeric(out["x_off"], errors="coerce")
        y_off = pd.to_numeric(out["y_off"], errors="coerce")
        dx_prev = x_off - x_off.shift(1)
        dy_prev = y_off - y_off.shift(1)
        distance_from_last = np.hypot(dx_prev, dy_prev)
        out["distance_from_last_event"] = pd.array(distance_from_last, dtype="Float64")
        if "seconds_since_last_event" in out.columns:
            seconds_delta = pd.to_numeric(out["seconds_since_last_event"], errors="coerce")
            speed = distance_from_last / seconds_delta.replace(0, np.nan)
            out["event_speed_from_last_event"] = pd.array(speed, dtype="Float64")

        if "shot_distance_ft" not in out.columns:
            dx_goal = 89 - x_off
            out["shot_distance_ft"] = pd.array(np.hypot(dx_goal, y_off), dtype="Float64")
        if "shot_angle_deg" not in out.columns:
            dx_goal = (89 - x_off).clip(lower=0)
            angle = np.degrees(np.arctan2(y_off.abs(), dx_goal.replace(0, np.nan)))
            out["shot_angle_deg"] = pd.array(angle, dtype="Float64")

    event_key = out["Event"].astype(str).str.upper() if "Event" in out.columns else pd.Series("", index=out.index)
    event_api = out["eventType"].astype(str).str.lower() if "eventType" in out.columns else pd.Series("", index=out.index)
    shot_attempt = event_key.isin(["SHOT", "GOAL", "MISS", "BLOCK"]) | event_api.isin(
        ["shot-on-goal", "goal", "missed-shot", "blocked-shot"]
    )
    unblocked = event_key.isin(["SHOT", "GOAL", "MISS"]) | event_api.isin(
        ["shot-on-goal", "goal", "missed-shot"]
    )
    shot_on_goal = event_key.isin(["SHOT", "GOAL"]) | event_api.isin(["shot-on-goal", "goal"])
    out["is_shot_attempt"] = pd.Series(shot_attempt, index=out.index, dtype="boolean")
    out["is_unblocked_shot_attempt"] = pd.Series(unblocked, index=out.index, dtype="boolean")
    out["is_shot_on_goal"] = pd.Series(shot_on_goal, index=out.index, dtype="boolean")

    rebound = (
        out["is_unblocked_shot_attempt"].fillna(False)
        & out["is_unblocked_shot_attempt"].shift(1).fillna(False)
        & out.get("previous_event_same_team", pd.Series(False, index=out.index)).fillna(False)
        & pd.to_numeric(out.get("seconds_since_last_event"), errors="coerce").between(0, 3, inclusive="both")
    )
    out["is_rebound"] = pd.Series(rebound, index=out.index, dtype="boolean")

    if "shot_distance_ft" in out.columns:
        shot_distance = pd.to_numeric(out["shot_distance_ft"], errors="coerce").astype("Float64")
        y_off_abs = (
            pd.to_numeric(out["y_off"], errors="coerce").astype("Float64").abs()
            if "y_off" in out.columns
            else pd.Series(pd.NA, index=out.index, dtype="Float64")
        )
        high = shot_attempt & shot_distance.le(25) & y_off_abs.le(25)
        medium = shot_attempt & ~high & shot_distance.le(45)
        low = shot_attempt & shot_distance.gt(45)
        out["shot_danger_tier"] = pd.Series(
            np.select(
                [mask.fillna(False).to_numpy(dtype=bool) for mask in (high, medium, low)],
                ["high", "medium", "low"],
                default=pd.NA,
            ),
            index=out.index,
            dtype="string",
        )
        out["is_high_danger"] = pd.Series(out["shot_danger_tier"].eq("high"), index=out.index, dtype="boolean")

    return out


def finalize_game_data(
    df: pd.DataFrame,
    shifts_events: pd.DataFrame,
    shifts: pd.DataFrame,
    home_abbrev: str,
    away_abbrev: str,
    dedup_cols: Any,
    meta_vals: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Concatenate and finalize the enriched NHL game table."""
    shifts_events = shifts_events.copy()
    shifts_events.columns = dedup_cols(shifts_events.columns)
    data = pd.concat([df, shifts_events], ignore_index=True)
    data.columns = dedup_cols(data.columns)

    sort_priority = {
        "PGSTR": 1, "PGEND": 2, "ANTHEM": 3, "EGT": 3, "CHL": 3, "DELPEN": 3,
        "BLOCK": 3, "GIVE": 3, "HIT": 3, "MISS": 3, "SHOT": 3, "TAKE": 3,
        "GOAL": 5, "STOP": 6, "PENL": 7, "PBOX": 7, "PSTR": 7, "ON": 8, "OFF": 8,
        "EISTR": 9, "EIEND": 10, "FAC": 12, "PEND": 13, "SOC": 14, "GEND": 15, "GOFF": 16,
    }
    data["Priority"] = data["Event"].map(sort_priority).fillna(99).astype(int)
    strength_col = "Str" if "Str" in data.columns else ("strength" if "strength" in data.columns else None)
    sort_cols = ["elapsedTime", "Priority"] + ([strength_col] if strength_col else [])
    sort_asc = [True, True] + ([True] if strength_col else [])
    data = data.sort_values(by=sort_cols, ascending=sort_asc, kind="mergesort")
    legacy_to_canonical_event = {
        "PGSTR": "pregame-start",
        "PGEND": "pregame-end",
        "ANTHEM": "anthem",
        "EGT": "early-game-termination",
        "CHL": "coach-challenge",
        "DELPEN": "delayed-penalty",
        "ON": "on",
        "OFF": "off",
        "GOAL": "goal",
        "SHOT": "shot-on-goal",
        "MISS": "missed-shot",
        "BLOCK": "blocked-shot",
        "FAC": "faceoff",
        "HIT": "hit",
        "GIVE": "giveaway",
        "TAKE": "takeaway",
        "PENL": "penalty",
        "PEN": "penalty",
        "STOP": "stoppage",
        "PSTR": "period-start",
        "PEND": "period-end",
        "EISTR": "early-intermission-start",
        "EIEND": "early-intermission-end",
        "SOC": "shootout-completed",
        "GEND": "game-end",
        "GOFF": "game-official",
    }

    data = data.drop(columns=["Priority"]).rename(
        columns={
            "eventOwnerTeamId": "teamId_",
            "Str": "strength",
            "api_event": "eventType",
            "Description": "eventDescription",
            "#": "eventNumber",
        }
    )
    if "eventType" in data.columns and "Event" in data.columns:
        missing_event_type = data["eventType"].isna() | data["eventType"].astype(str).eq("")
        if missing_event_type.any():
            data.loc[missing_event_type, "eventType"] = (
                data.loc[missing_event_type, "Event"].astype(str).str.upper().map(legacy_to_canonical_event)
            )
    elif "Event" in data.columns:
        data["eventType"] = data["Event"].astype(str).str.upper().map(legacy_to_canonical_event)

    if {"playerId", "positionCode"}.issubset(shifts.columns):
        goalies = shifts.rename(columns={"playerId": "player1Id"})[["player1Id", "positionCode"]]
        goalies["isGoalie"] = pd.to_numeric(goalies["positionCode"].eq("G"), errors="coerce").fillna(0).astype(int)
        data = data.merge(goalies[["player1Id", "isGoalie"]].drop_duplicates(), on=["player1Id", "isGoalie"], how="left")

    if meta_vals:
        for key, value in meta_vals.items():
            data[key] = value
    else:
        meta_cols = ["gameId", "venue", "venueLocation", "scrapedOn", "source", "gameDate", "gameType", "startTimeUTC", "easternUTCOffset", "venueUTCOffset"]
        for col in meta_cols:
            col_val = data.loc[data[col].notna(), col].iloc[0] if col in data.columns and data[col].notna().any() else None
            data[col] = col_val

    shift_cols = ["shift_number", "event", "player_name", "jersey_number", "team_type", "team_name", "duration_seconds", "sweaterNumber", "positionCode", "headshot"]
    data = data.drop(columns=shift_cols, errors="ignore")
    data["eventTeam"] = data["isHome"].map({1: home_abbrev, 0: away_abbrev})
    data["eventNumber"] = np.arange(1, len(data) + 1)
    data["homeTeam"] = home_abbrev
    data["awayTeam"] = away_abbrev
    for col in ["awaySOG", "homeSOG", "homeScore", "awayScore"]:
        if col not in data.columns:
            data[col] = pd.NA
        data[col] = pd.to_numeric(data[col], errors="coerce").ffill().fillna(0).astype(int)
    if "teamId" in data.columns and "teamId_" in data.columns:
        mask = data["teamId"].isna() & data["teamId_"].notnull()
        data.loc[mask, "teamId"] = data.loc[mask, "teamId_"]

    data = add_attacking_frame_coordinates(data)
    data = add_game_pbp_context(data)
    data = data.drop(columns=["merge_idx", "timeRemaining_api", "typeCode_1", "html_event"], errors="ignore")
    return normalize_table(data, "pbp")
