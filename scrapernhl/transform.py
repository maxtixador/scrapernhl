"""All data transformations in one place."""

import logging
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import LEAGUES, LeagueConfig, LeagueType, get_ot_period_length

LOG = logging.getLogger(__name__)


# ============================================================================
# Play-by-Play Transformations
# ============================================================================


def transform_pbp(
    events: list,
    league: LeagueType,
    nhlify: bool = True,
    game_id: int | str | None = None,
    season_id: int | None = None,
    is_playoff: bool = False,
    home_team_id: int | str | None = None,
) -> pd.DataFrame:
    """Transform play-by-play to standard format.

    Parameters
    ----------
    events:
        Raw event list from parse_pbp().
    league:
        League code ('nhl', 'ahl', 'pwhl', 'ohl', 'whl', 'qmjhl').
    nhlify:
        Merge shot+goal duplicate rows emitted by HockeyTech feeds.
    game_id:
        Optional game identifier; added as a column when provided.
    season_id:
        League-specific season ID (e.g. 90 for AHL 2024-25).  Used to look
        up the correct OT period length when the league's OT format has
        changed over time (see LeagueConfig.ot_period_length_history).
    is_playoff:
        Set True for playoff games.  All leagues use 20-minute (1200 s)
        sudden-death OT in the playoffs regardless of the regular-season OT
        length configured in LeagueConfig.ot_period_length.
    home_team_id:
        For NHL games: the home team's numeric ID.  When provided,
        ``score_home`` / ``score_away`` are computed correctly for the NHL
        feed which uses ``eventOwnerTeamId`` rather than a ``home`` flag.
    """
    if not events:
        return pd.DataFrame()

    df = pd.DataFrame(events)
    config = LEAGUES[league]

    # For NHL, flatten the nested 'details' dict so downstream steps have
    # direct access to fields like eventOwnerTeamId, xCoord, yCoord.
    if league == 'nhl' and 'details' in df.columns:
        details_expanded = df['details'].apply(
            lambda d: d if isinstance(d, dict) else {}
        )
        details_df = pd.json_normalize(details_expanded.tolist())
        for col in details_df.columns:
            if col not in df.columns:
                df[col] = details_df[col].values
        # Guard against any duplicate columns left over from the expansion.
        if df.columns.duplicated().any():
            df = df.loc[:, ~df.columns.duplicated(keep='first')]

    # Flatten periodDescriptor.number → period for NHL
    if league == 'nhl':
        if 'period' not in df.columns and 'periodDescriptor' in df.columns:
            df['period'] = df['periodDescriptor'].apply(
                lambda d: d.get('number') if isinstance(d, dict) else None
            )

    # Apply transformations in sequence
    df = _normalize_periods(df, league)
    df = _normalize_times(df, league, config, season_id=season_id, is_playoff=is_playoff)
    df = _normalize_events(df, league)
    df = _normalize_players(df, league)
    df = _normalize_coordinates(df, config)
    df = _normalize_strength(df, league)

    # NHL: map API-specific field names to canonical schema columns
    if league == 'nhl':
        df = _normalize_nhl_fields(df, home_team_id=home_team_id)
    else:
        df = _normalize_hockeytech_team_context(df)

    # Merge shot+goal duplicate rows for all HockeyTech leagues BEFORE
    # computing cumulative scores so scores reflect the final event stream.
    # AHL/PWHL emit a separate 'goal' event even though the shot event already
    # has isGoal=True; OHL/WHL/QMJHL do the same.  nhlify=False lets callers
    # skip this step and keep both rows.
    if nhlify and league != 'nhl':
        df = nhlify_goals(df)

    df = _calculate_scores(df, home_team_id=home_team_id)
    df = _add_metadata(df, league, game_id=game_id)
    df = _drop_internal_columns(df)

    return df


def _normalize_periods(df: pd.DataFrame, league: str) -> pd.DataFrame:
    """Normalize period numbers."""
    if 'period' not in df.columns:
        return df

    # ---- hockeytech_b (OHL / WHL / QMJHL) ----
    # Most events only carry `period_id` (always numeric); goal events also
    # carry a text `period` field ("1st","2nd","3rd","OT","1st OT"…).
    # Prioritise period_id (reliable), fall back to mapped text period.
    if league in ['qmjhl', 'ohl', 'whl']:
        suffix = {1: 'st', 2: 'nd', 3: 'rd'}
        ot_map = {f"{i}{suffix.get(i, 'th')} OT": i + 3 for i in range(1, 10)}
        text_map = {"1st": 1, "2nd": 2, "3rd": 3, "OT": 4}
        period_map = {**text_map, **ot_map}
        # map() maps matched text values to ints; fillna() restores unmapped
        # (already-numeric period_id values), avoiding the FutureWarning that
        # replace() emits when it silently downcasts object→int.
        df['period'] = df['period'].map(period_map).fillna(df['period'])

        # Fill NaN period from period_id (present in most event types)
        if 'period_id' in df.columns:
            df['period'] = df['period'].fillna(
                pd.to_numeric(df['period_id'], errors='coerce')
            )

    # ---- hockeytech_a (AHL / PWHL) ----
    # After parsers.py unpack, period is a plain string like "1"/"OT1".
    # Guard against old dict form just in case.
    if league in ['ahl', 'pwhl']:
        df['period'] = df['period'].apply(
            lambda x: x.get('id', 1) if isinstance(x, dict) else x
        )
        # PWHL / AHL send OT periods as "OT1", "OT2", …
        ot_map = {f"OT{i}": i + 3 for i in range(1, 10)}
        df['period'] = df['period'].map(ot_map).fillna(df['period'])

    # Convert to numeric
    df['period'] = pd.to_numeric(df['period'], errors='coerce')

    # Fill remaining NaN periods by forward/back-fill within non-shootout rows
    m_so = df['event'].eq('shootout') if 'event' in df.columns else pd.Series(False, index=df.index)
    df.loc[~m_so, 'period'] = df.loc[~m_so, 'period'].ffill().bfill()

    return df


def _normalize_times(
    df: pd.DataFrame,
    league: str,
    config: "LeagueConfig",
    season_id: int | None = None,
    is_playoff: bool = False,
) -> pd.DataFrame:
    """Normalize time fields."""
    # All HockeyTech leagues (AHL/PWHL after parser unpack, OHL/WHL/QMJHL)
    # expose their per-period elapsed time under a top-level 'time' column.
    # NHL uses 'timeInPeriod'.
    time_col_map = {
        'nhl': 'timeInPeriod',
        'ahl': 'time',
        'pwhl': 'time',
        'ohl': 'time',
        'whl': 'time',
        'qmjhl': 'time',
    }

    source_col = time_col_map.get(league, 'time')

    if source_col in df.columns:
        df['elapsedTime'] = df[source_col]

    # NOTE (WHL older seasons): some penalty events in pre-~season-283 WHL games
    # omit the 'time' field entirely at the API level.  There is no way to recover
    # the elapsed time for those rows; they will have NaN time_seconds / game_seconds.
    # This is an upstream data gap, not a parser bug.

    # Convert to seconds using vectorised string operations.
    # Handles both "MM:SS" and "HH:MM:SS" formats without row-wise .apply().
    if 'elapsedTime' in df.columns:
        df['time_seconds'] = _time_to_seconds_vectorized(df['elapsedTime'])
        # Only calculate game_seconds if period is available.
        # Regulation periods are 1200 s; OT uses the league-configured length
        # (regular-season OT is shorter for most non-NHL leagues).
        # Playoff OT reverts to full 20-min periods — callers must account for
        # that separately when the game type is known.
        if 'period' in df.columns:
            ot_len = get_ot_period_length(config, season_id, is_playoff)
            period = pd.to_numeric(df['period'], errors='coerce')
            reg = period <= 3
            df['game_seconds'] = np.where(
                reg,
                df['time_seconds'] + (period - 1) * 1200,
                df['time_seconds'] + 3 * 1200 + (period - 4) * ot_len,
            )

    return df


def _normalize_events(df: pd.DataFrame, league: str) -> pd.DataFrame:
    """Normalize event types to lowercase strings."""
    event_map = {
        'nhl': 'typeDescKey',
        'ahl': 'event',
        'pwhl': 'event',
        'ohl': 'event',
        'whl': 'event',
        'qmjhl': 'event',
    }

    source_col = event_map.get(league, 'event')
    if source_col in df.columns and source_col != 'event':
        df['event'] = df[source_col]

    # Canonicalize to lowercase stripped strings; preserves None/NaN.
    if 'event' in df.columns:
        df['event'] = df['event'].apply(
            lambda x: x.strip().lower() if isinstance(x, str) else x
        )

    return df


def _normalize_players(df: pd.DataFrame, league: LeagueType) -> pd.DataFrame:
    """Normalize player fields."""
    config = LEAGUES[league]

    if config.pbp_style == 'hockeytech_a':
        # AHL/PWHL: flatten nested player objects
        df = _flatten_player_objects(df)
    elif config.pbp_style == 'hockeytech_b':
        # HockeyTech uses an empty string when a goal has no first or second assist.
        for column in ('assist1_player_id', 'assist2_player_id'):
            if column in df.columns:
                df[column] = df[column].replace('', pd.NA)

    # Expand on-ice arrays (plus/minus) then drop the raw list-of-dict columns;
    # the extracted plusPlayer1Id…plusPlayer5Id / minusPlayer1Id…minusPlayer5Id
    # columns carry the player IDs and nothing unique is discarded.
    if 'plus' in df.columns:
        df = _expand_on_ice(df, 'plus')
        df = df.drop(columns=['plus'])
    if 'minus' in df.columns:
        df = _expand_on_ice(df, 'minus')
        df = df.drop(columns=['minus'])

    return df


def _normalize_nhl_fields(
    df: pd.DataFrame,
    home_team_id: int | str | None = None,
) -> pd.DataFrame:
    """Map NHL API field names to the canonical schema columns.

    The NHL API uses camelCase field names that differ from the HockeyTech
    (snake_case) convention.  This step fills the canonical columns so
    downstream analysis and the public schema work the same way for NHL.
    """
    # Coordinates: NHL xCoord/yCoord are already in feet, map directly to x/y.
    if 'xCoord' in df.columns and 'x' not in df.columns:
        df['x'] = pd.to_numeric(df['xCoord'], errors='coerce').round(2)
    if 'yCoord' in df.columns and 'y' not in df.columns:
        df['y'] = pd.to_numeric(df['yCoord'], errors='coerce').round(2)

    # Shot metrics from the already-in-feet coordinates.
    if 'x' in df.columns and 'y' in df.columns:
        goal_x = 89.0
        x_from_goal = df['x'].abs() - goal_x
        y_from_goal = df['y']
        df['shot_distance_ft'] = np.sqrt(x_from_goal ** 2 + y_from_goal ** 2).round(2)
        df['shot_angle_deg'] = np.degrees(
            np.arctan2(y_from_goal.abs(), x_from_goal.abs())
        ).round(2)

    # SOG: fix the mangled snake_case that _to_snake_case produces for SOG.
    for src, dst in (('awaySOG', 'away_sog'), ('homeSOG', 'home_sog'),
                     ('awaySog', 'away_sog'), ('homeSog', 'home_sog')):
        if src in df.columns and dst not in df.columns:
            df[dst] = pd.to_numeric(df[src], errors='coerce')
    # Scores: awayScore/homeScore are only present on some events — ffill.
    for src, dst in (('awayScore', 'away_score'), ('homeScore', 'home_score')):
        if src in df.columns and dst not in df.columns:
            df[dst] = pd.to_numeric(df[src], errors='coerce')
    for col in ('away_sog', 'home_sog', 'away_score', 'home_score'):
        if col in df.columns:
            df[col] = df[col].ffill().fillna(0).astype('Int64')

    # team_id: use eventOwnerTeamId as the canonical team_id for the event.
    if 'eventOwnerTeamId' in df.columns and 'team_id' not in df.columns:
        df['team_id'] = df['eventOwnerTeamId']

    # home flag: '1' if the event owner is the home team, '0' otherwise.
    if home_team_id is not None and 'eventOwnerTeamId' in df.columns and 'home' not in df.columns:
        owner = pd.to_numeric(df['eventOwnerTeamId'], errors='coerce')
        hid = pd.to_numeric(home_team_id, errors='coerce')
        df['home'] = owner.eq(hid).where(owner.notna()).map({True: '1', False: '0'})

    # player_id: pick the primary player for the event type.
    if 'player_id' not in df.columns and 'event' in df.columns:
        nhl_primary_player: dict[str, str] = {
            'faceoff': 'winningPlayerId',
            'shot-on-goal': 'shootingPlayerId',
            'missed-shot': 'shootingPlayerId',
            'blocked-shot': 'shootingPlayerId',
            'goal': 'scoringPlayerId',
            'hit': 'hittingPlayerId',
            'penalty': 'committedByPlayerId',
            'giveaway': 'playerId',
            'takeaway': 'playerId',
        }
        player_id_series = pd.array([pd.NA] * len(df), dtype="Int64")
        for evt, col in nhl_primary_player.items():
            if col in df.columns:
                mask = df['event'].eq(evt)
                vals = pd.to_numeric(df.loc[mask, col], errors='coerce').array
                player_id_series[df.index[mask]] = vals
        df['player_id'] = player_id_series

    # player_team_id: fill NA values (or create column) from eventOwnerTeamId.
    if 'eventOwnerTeamId' in df.columns:
        owner_team = pd.to_numeric(df['eventOwnerTeamId'], errors='coerce').astype('Int64')
        if 'player_team_id' not in df.columns:
            df['player_team_id'] = owner_team
        else:
            df['player_team_id'] = df['player_team_id'].fillna(owner_team)

    # Drop source camelCase columns that have been remapped to canonical
    # snake_case names so _normalize_public_dataframe doesn't create a second
    # snake_case copy (e.g. awayScore → away_score again).
    _drop_after_remap = [
        'awaySOG', 'homeSOG', 'awaySog', 'homeSog',
        'awayScore', 'homeScore',
        'xCoord', 'yCoord',
        'playerId',
    ]
    df = df.drop(columns=[c for c in _drop_after_remap if c in df.columns])

    return df


def _normalize_hockeytech_team_context(df: pd.DataFrame) -> pd.DataFrame:
    """Fill event-team identifiers from HockeyTech's mixed event payloads.

    HockeyTech does not put ``team_code`` on every event. Shots/goals/hits
    often carry it inside nested player dictionaries, faceoffs carry only the
    winning team id, and goalie-change rows usually carry the explicit
    team_id/team_code pair. This function normalizes those into top-level
    ``team_id`` and ``team_code`` columns for public analysis.
    """
    if df.empty:
        return df

    out = df.copy()

    if "team_id" not in out.columns:
        out["team_id"] = pd.NA
    if "team_code" not in out.columns:
        out["team_code"] = pd.NA

    if "win_team_id" in out.columns:
        win_team_id = pd.to_numeric(out["win_team_id"], errors="coerce").astype("Int64")
        team_id = pd.to_numeric(out["team_id"], errors="coerce").astype("Int64")
        out["team_id"] = team_id.fillna(win_team_id)
    else:
        out["team_id"] = pd.to_numeric(out["team_id"], errors="coerce").astype("Int64")

    team_code_by_id: dict[int, str] = {}

    explicit_team_id = pd.to_numeric(out["team_id"], errors="coerce")
    explicit_team_code = out["team_code"]
    for team_id, team_code in zip(explicit_team_id, explicit_team_code, strict=False):
        if pd.notna(team_id) and isinstance(team_code, str) and team_code.strip():
            team_code_by_id[int(team_id)] = team_code.strip()

    dict_columns = [
        "player",
        "goal_scorer",
        "assist1_player",
        "assist2_player",
        "hitter",
    ]
    for column in dict_columns:
        if column not in out.columns:
            continue
        for value in out[column]:
            if not isinstance(value, dict):
                continue
            raw_team_id = value.get("team_id")
            raw_team_code = value.get("team_code")
            team_id = pd.to_numeric(raw_team_id, errors="coerce")
            if pd.notna(team_id) and isinstance(raw_team_code, str) and raw_team_code.strip():
                team_code_by_id[int(team_id)] = raw_team_code.strip()

    if team_code_by_id:
        derived_team_code = out["team_id"].map(team_code_by_id)
        out["team_code"] = out["team_code"].where(out["team_code"].notna(), derived_team_code)

    if "player_id" in out.columns:
        if "player_team_id" not in out.columns:
            out["player_team_id"] = pd.NA
        player_team_id = pd.to_numeric(out["player_team_id"], errors="coerce").astype("Int64")
        event_team_id = pd.to_numeric(out["team_id"], errors="coerce").astype("Int64")
        has_player = pd.to_numeric(out["player_id"], errors="coerce").notna()
        out["player_team_id"] = player_team_id.mask(player_team_id.isna() & has_player, event_team_id)

    return out


def _normalize_coordinates(df: pd.DataFrame, config: "LeagueConfig") -> pd.DataFrame:
    """Normalize coordinates to feet, centered at ice center (0, 0).

    Both canvas types are mapped to the same coordinate system:
      x: -100 (left boards) to +100 (right boards) feet from center ice
      y: -42.5 (one board) to +42.5 (other board) feet from center ice

    Shot distance and angle are then computed from the goal at (±89, 0) —
    i.e., the standard NHL goal-line position 11 ft from the end boards.
    abs(x) is used so both offensive zones map to the same end, which lets
    distance/angle be compared across teams without knowing shooting direction.
    """
    if 'x_location' not in df.columns or 'y_location' not in df.columns:
        return df

    canvas_x, canvas_y = config.canvas_size
    x_loc = pd.to_numeric(df['x_location'], errors='coerce')
    y_loc = pd.to_numeric(df['y_location'], errors='coerce')

    if canvas_x == 850:  # AHL/PWHL: origin is top-left corner of canvas
        # Scale to feet, then shift so center ice = (0, 0)
        df['x'] = (x_loc / canvas_x * 200 - 100).round(2)
        df['y'] = (y_loc / canvas_y * 85 - 42.5).round(2)
    else:  # OHL/WHL/QMJHL: canvas center is already ice center for x
        # x scale: 600 px = 200 ft  →  1 px = 1/3 ft (correct)
        df['x'] = ((x_loc - canvas_x / 2) / 3).round(2)
        # y scale: 300 px = 85 ft  →  1 px = 85/300 ft (was /3 = 100 ft, wrong)
        df['y'] = ((y_loc - canvas_y / 2) * (85 / canvas_y)).round(2)

    # Shot metrics: distance and angle from the goal at (±89, 0).
    # goal_x = 89 ft from center ice (goal line is 11 ft from end boards).
    # Using abs(x) maps both ends to the positive-x goal so that
    # distance/angle are zone-agnostic and comparable across the full game.
    goal_x = 89.0
    x_from_goal = df['x'].abs() - goal_x  # negative = shot in front of net
    y_from_goal = df['y']
    df['shot_distance_ft'] = np.sqrt(
        x_from_goal ** 2 + y_from_goal ** 2
    ).round(2)
    # Angle: 0° = straight on, 90° = directly to the side at the post line
    df['shot_angle_deg'] = np.degrees(
        np.arctan2(y_from_goal.abs(), x_from_goal.abs())
    ).round(2)

    return df


def _normalize_strength(df: pd.DataFrame, league: str) -> pd.DataFrame:
    """Normalize strength descriptions."""

    if league == 'nhl':
        pass
    else:
        # goal_type handling
        if "goal_type_name" in df.columns:
            df["goal_type_name"] = df["goal_type_name"].replace({"": "EV", "EN": "EN.EV"})
        if "goal_type" in df.columns:
            df["goal_type"] = df["goal_type"].replace({"": "EV", "EN": "EN.EV"})
    return df


def _calculate_scores(
    df: pd.DataFrame,
    home_team_id: int | str | None = None,
) -> pd.DataFrame:
    """Calculate cumulative score columns (score_home, score_away).

    For HockeyTech feeds (AHL/PWHL/OHL/WHL/QMJHL) the ``home`` column
    (string '1'/'0') is used to attribute each goal.

    For NHL feeds, ``home`` is absent.  When ``home_team_id`` is provided
    the ``eventOwnerTeamId`` column is compared against it to attribute
    goals.  Without ``home_team_id`` the columns still appear but remain
    zero — callers should supply the ID for correct scores.
    """
    if 'event' not in df.columns:
        return df

    m_goal = df['event'].eq('goal')

    if 'home' in df.columns:
        # HockeyTech path: 'home' column is '1' (home) or '0' (away)
        home = pd.to_numeric(
            df['home'], errors='coerce'
        ).fillna(-1)
        df['_home_goal'] = (m_goal & home.eq(1)).astype(int)
        df['_away_goal'] = (m_goal & home.eq(0)).astype(int)
    elif home_team_id is not None and 'eventOwnerTeamId' in df.columns:
        # NHL path: compare eventOwnerTeamId to the known home team ID
        owner = pd.to_numeric(df['eventOwnerTeamId'], errors='coerce')
        hid = pd.to_numeric(home_team_id, errors='coerce')
        df['_home_goal'] = (m_goal & owner.eq(hid)).astype(int)
        df['_away_goal'] = (m_goal & owner.ne(hid) & owner.notna()).astype(int)
    else:
        # No home attribution available — produce zero columns so downstream
        # code can always assume the columns exist.
        df['_home_goal'] = 0
        df['_away_goal'] = 0

    df['score_home'] = df['_home_goal'].cumsum()
    df['score_away'] = df['_away_goal'].cumsum()
    df = df.drop(columns=['_home_goal', '_away_goal'])

    return df


def _add_metadata(
    df: pd.DataFrame,
    league: str,
    game_id: int | str | None = None,
) -> pd.DataFrame:
    """Add metadata columns."""
    df['league'] = league.upper()
    if game_id is not None:
        df['game_id'] = game_id
    df['scraped_at'] = datetime.now(timezone.utc).isoformat()
    return df


def nhlify_goals(df: pd.DataFrame) -> pd.DataFrame:  # ✅ Correct function name
    """Merge shot+goal rows into single goal rows."""
    if df.empty or "event" not in df.columns:
        return df

    # Check if we have time_seconds column
    if "time_seconds" not in df.columns:
        return df

    # Sort by time — use the best available ordering columns.
    # Preserve the original API row order as a tiebreaker so that events with
    # identical timestamps (common in old-format games) are not scrambled.
    sort_cols = [c for c in ["period", "game_seconds", "time_seconds"] if c in df.columns]
    if not sort_cols:
        return df
    df = df.reset_index(drop=True)
    df["_orig_idx"] = df.index
    df = df.sort_values(sort_cols + ["_orig_idx"], kind="stable").reset_index(drop=True)
    df = df.drop(columns=["_orig_idx"])

    # Add next event indicators
    df["_next_event"] = df["event"].shift(-1)
    df["_next_time"] = df["time_seconds"].shift(-1)

    # Find shots followed by goals at same time
    mask = (
        df["event"].isin(["shot", "penaltyshot"]) &
        (df["_next_event"] == "goal") &
        (df["time_seconds"] == df["_next_time"])
    )

    if mask.any():
        shot_indices = df[mask].index
        goal_indices = shot_indices + 1

        # Copy shot data to goal rows.
        # Include both snake_case (OHL/WHL/QMJHL) and camelCase (AHL/PWHL) variants
        # so the merge works regardless of which naming convention the league uses.
        shot_cols = [
            "x_location", "y_location", "x_feet", "y_feet",
            "shot_type", "shotType",
            "shot_quality_description", "shotQuality",
            "shot_distance_ft", "shot_angle_deg",
        ]

        merged_shot_indices = []
        for shot_idx, goal_idx in zip(
            shot_indices, goal_indices, strict=False
        ):
            if goal_idx >= len(df):
                continue
            # Guard: after sorting, the next row should be the goal, but
            # confirm before clobbering data (e.g. two events at identical
            # time_seconds could shift the assumed adjacency).
            if df.at[goal_idx, 'event'] != 'goal':
                continue
            # Guard: only merge if both events belong to the same team.
            # A missed shot and an unrelated goal can coincide at the same
            # second; the 'home' flag (1=home, 0=away) disambiguates them.
            if 'home' in df.columns:
                shot_home = df.at[shot_idx, 'home']
                goal_home = df.at[goal_idx, 'home']
                if (pd.notna(shot_home) and pd.notna(goal_home)
                        and str(shot_home) != str(goal_home)):
                    continue
            for col in shot_cols:
                if col in df.columns:
                    if (pd.isna(df.at[goal_idx, col])
                            and pd.notna(df.at[shot_idx, col])):
                        df.at[goal_idx, col] = df.at[shot_idx, col]
            merged_shot_indices.append(shot_idx)

        # Remove only shot rows that were successfully merged
        if merged_shot_indices:
            df = df.drop(index=merged_shot_indices).reset_index(drop=True)

    # Cleanup
    df = df.drop(columns=["_next_event", "_next_time"], errors="ignore")

    return df


# ============================================================================
# Goal Replay Tracking Transformations
# ============================================================================

def tracking_dict_to_df(
    frames: list,
    roster: pd.DataFrame | list[dict] | None = None,
    event_context: dict | None = None,
    game_context: dict | None = None,
    svg_width: int = 2400,
    svg_height: int = 1020,
    rink_length: int = 200,
    rink_width: int = 85,
    extra: bool = True,
) -> pd.DataFrame:
    """Convert NHL goal-replay sprite frames into a tidy DataFrame.

    Each row represents one entity (player or puck) at one timestamp.

    Parameters
    ----------
    frames:
        Raw frame list returned by ``HockeyScraper.goal_replay()``.  Each
        frame is a dict with keys ``timeStamp`` (int) and ``onIce`` (dict
        mapping sprite IDs to entity dicts with ``x``, ``y``, ``playerId``,
        ``teamId``, etc.).
    roster:
        Optional roster data used to enrich replay rows with player metadata.
        Accepts either a DataFrame or raw ``rosterSpots`` records from
        ``HockeyScraper.get_game_data(...).get("rosterSpots")``.
    event_context:
        Optional play-level metadata to stamp on each tracking row, such as
        goal event identifiers, period/time, scorer, or replay URL.
    game_context:
        Optional game-level metadata to stamp on each tracking row, such as
        game date, type, venue, and home/away teams.
    svg_width:
        Width of the SVG canvas in pixels (default 2400).
    svg_height:
        Height of the SVG canvas in pixels (default 1020).
    rink_length:
        Rink length in feet (default 200).
    rink_width:
        Rink width in feet (default 85).
    extra:
        When ``True`` (default), add frame-to-frame movement columns
        ``frame``, ``dx``, ``dy``, ``dt``, and ``speed`` (feet per frame).

    Returns
    -------
    pd.DataFrame
        Columns include the original sprite coordinates ``raw_x`` /
        ``raw_y`` plus public feet-based coordinates ``x`` / ``y`` that
        match the `play_by_play()` coordinate system. ``rink_x`` /
        ``rink_y`` remain available as explicit aliases of the same feet-based
        values. Other core columns include ``entity_id``, ``id``,
        ``playerId``, ``teamId``, ``timeStamp``, and ``is_puck``.
        When ``roster`` is provided, additional columns such as
        ``fullName``, ``firstName``, ``lastName``, ``positionCode``, and
        ``sweaterNumber`` are merged in when available.
        When ``event_context`` / ``game_context`` are provided, their keys are
        added as constant columns on every row.
        When ``extra=True``: also ``frame``, ``dx``, ``dy``, ``dt``,
        ``speed``.

    Notes
    -----
    Approach inspired by code shared by @the_bucketless.
    """
    df = pd.concat(
        [
            pd.DataFrame(frame["onIce"]).T.assign(timeStamp=frame["timeStamp"])
            for frame in frames
        ]
    )

    df = df.reset_index().rename(columns={"index": "entity_id"})

    df["playerId"] = pd.to_numeric(df["playerId"], errors="coerce")
    df["teamId"] = pd.to_numeric(df["teamId"], errors="coerce")
    if "sweaterNumber" in df.columns:
        df["sweaterNumber"] = pd.to_numeric(df["sweaterNumber"], errors="raise").astype("Int64")

    # Preserve original sprite coordinates before projecting them to the
    # public PBP feet-based coordinate system.
    df["raw_x"] = pd.to_numeric(df["x"], errors="coerce")
    df["raw_y"] = pd.to_numeric(df["y"], errors="coerce")

    # Convert SVG canvas coordinates → rink coordinates (feet, origin = center)
    df["rink_x"] = df["raw_x"] * rink_length / svg_width - rink_length / 2
    df["rink_y"] = rink_width / 2 - df["raw_y"] * rink_width / svg_height
    df["x"] = df["rink_x"]
    df["y"] = df["rink_y"]

    df["is_puck"] = df["playerId"].isna()

    roster_df = _normalize_tracking_roster(roster)
    if roster_df is not None:
        df = df.merge(roster_df, on="playerId", how="left")

    if game_context:
        for key, value in game_context.items():
            df[key] = value

    if event_context:
        for key, value in event_context.items():
            df[key] = value

    df = _add_tracking_team_context(df)

    df = df.sort_values(["entity_id", "timeStamp"]).reset_index(drop=True)

    if extra:
        df["frame"] = df["timeStamp"] - df["timeStamp"].min()
        df["dx"] = df.groupby("entity_id")["rink_x"].diff()
        df["dy"] = df.groupby("entity_id")["rink_y"].diff()
        df["dt"] = df.groupby("entity_id")["frame"].diff()
        df["speed"] = ((df["dx"] ** 2 + df["dy"] ** 2) ** 0.5) / df["dt"]

    return df


def _add_tracking_team_context(df: pd.DataFrame) -> pd.DataFrame:
    required_game_cols = {"homeTeamId", "awayTeamId", "homeTeam", "awayTeam"}
    if not required_game_cols.issubset(df.columns):
        return df

    home_team_id = pd.to_numeric(df["homeTeamId"], errors="coerce")
    away_team_id = pd.to_numeric(df["awayTeamId"], errors="coerce")
    entity_team_id = pd.to_numeric(df["teamId"], errors="coerce")

    is_home_team = entity_team_id.eq(home_team_id)
    is_away_team = entity_team_id.eq(away_team_id)
    entity_team = (
        df["homeTeam"].where(is_home_team, df["awayTeam"].where(is_away_team))
        .astype("string")
    )
    entity_team_side = pd.Series("unknown", index=df.index, dtype="string")
    entity_team_side = entity_team_side.mask(is_home_team, "home")
    entity_team_side = entity_team_side.mask(is_away_team, "away")

    df["entityTeam"] = entity_team
    df["entityTeamSide"] = entity_team_side
    df["isHomeTeam"] = is_home_team.fillna(False)

    if "eventTeamId" in df.columns:
        event_team_id = pd.to_numeric(df["eventTeamId"], errors="coerce")
        is_event_team_home = event_team_id.eq(home_team_id)
        is_event_team_away = event_team_id.eq(away_team_id)

        event_team = (
            df["homeTeam"].where(is_event_team_home, df["awayTeam"].where(is_event_team_away))
            .astype("string")
        )
        event_team_side = pd.Series("unknown", index=df.index, dtype="string")
        event_team_side = event_team_side.mask(is_event_team_home, "home")
        event_team_side = event_team_side.mask(is_event_team_away, "away")

        df["eventTeam"] = event_team
        df["eventTeamSide"] = event_team_side
        df["isEventTeam"] = entity_team_id.eq(event_team_id).fillna(False)

    df = _add_tracking_direction_context(df)

    return df


def _add_tracking_direction_context(df: pd.DataFrame) -> pd.DataFrame:
    if "homeTeamDefendingSide" not in df.columns:
        return df

    defending_side = df["homeTeamDefendingSide"].astype("string").str.lower()
    home_attacking_side = pd.Series(pd.NA, index=df.index, dtype="string")
    home_attacking_side = home_attacking_side.mask(defending_side.eq("left"), "right")
    home_attacking_side = home_attacking_side.mask(defending_side.eq("right"), "left")

    away_attacking_side = pd.Series(pd.NA, index=df.index, dtype="string")
    away_attacking_side = away_attacking_side.mask(home_attacking_side.eq("left"), "right")
    away_attacking_side = away_attacking_side.mask(home_attacking_side.eq("right"), "left")

    if "eventTeamSide" in df.columns:
        event_team_attacking_side = pd.Series(pd.NA, index=df.index, dtype="string")
        event_team_attacking_side = event_team_attacking_side.mask(df["eventTeamSide"].eq("home"), home_attacking_side)
        event_team_attacking_side = event_team_attacking_side.mask(df["eventTeamSide"].eq("away"), away_attacking_side)
        df["eventTeamAttackingSide"] = event_team_attacking_side
        df["eventTeamDefendingSide"] = _flip_side(event_team_attacking_side)

        if "rink_x" in df.columns:
            df["eventTeamRinkX"] = _orient_rink_x(df["rink_x"], event_team_attacking_side)
            df["eventTeamZone"] = _classify_tracking_zone(df["eventTeamRinkX"])

    if "entityTeamSide" in df.columns:
        entity_attacking_side = pd.Series(pd.NA, index=df.index, dtype="string")
        entity_attacking_side = entity_attacking_side.mask(df["entityTeamSide"].eq("home"), home_attacking_side)
        entity_attacking_side = entity_attacking_side.mask(df["entityTeamSide"].eq("away"), away_attacking_side)
        df["entityAttackingSide"] = entity_attacking_side
        df["entityDefendingSide"] = _flip_side(entity_attacking_side)

        if "rink_x" in df.columns:
            df["entityRinkX"] = _orient_rink_x(df["rink_x"], entity_attacking_side)
            df["entityZone"] = _classify_tracking_zone(df["entityRinkX"])

    return df


def _flip_side(side: pd.Series) -> pd.Series:
    flipped = pd.Series(pd.NA, index=side.index, dtype="string")
    flipped = flipped.mask(side.eq("left"), "right")
    flipped = flipped.mask(side.eq("right"), "left")
    return flipped


def _orient_rink_x(rink_x: pd.Series, attacking_side: pd.Series) -> pd.Series:
    oriented = pd.to_numeric(rink_x, errors="coerce")
    oriented = oriented.where(attacking_side.ne("left"), -oriented)
    return oriented


def _classify_tracking_zone(attacking_rink_x: pd.Series, offensive_blue_line: float = 25.0) -> pd.Series:
    x_vals = pd.to_numeric(attacking_rink_x, errors="coerce")
    zone = pd.Series(pd.NA, index=attacking_rink_x.index, dtype="string")
    zone = zone.mask(x_vals.ge(offensive_blue_line), "O")
    zone = zone.mask(x_vals.le(-offensive_blue_line), "D")
    zone = zone.mask(x_vals.abs().lt(offensive_blue_line), "N")
    return zone


def _normalize_tracking_roster(roster: pd.DataFrame | list[dict] | None) -> pd.DataFrame | None:
    if roster is None:
        return None

    if isinstance(roster, pd.DataFrame):
        roster_df = roster.copy()
    else:
        roster_df = pd.json_normalize(roster, sep=".")

    if roster_df.empty or "playerId" not in roster_df.columns:
        return None

    if "fullName" not in roster_df.columns:
        first_series = None
        last_series = None
        for candidate in ("firstName.default", "firstName", "first_name"):
            if candidate in roster_df.columns:
                first_series = roster_df[candidate].astype("string")
                break
        for candidate in ("lastName.default", "lastName", "last_name"):
            if candidate in roster_df.columns:
                last_series = roster_df[candidate].astype("string")
                break
        if first_series is not None and last_series is not None:
            roster_df["firstName"] = first_series
            roster_df["lastName"] = last_series
            roster_df["fullName"] = (
                first_series.fillna("").str.cat(last_series.fillna(""), sep=" ").str.strip()
            )

    keep_cols = [
        "playerId",
        "fullName",
        "firstName",
        "lastName",
        "positionCode",
        "sweaterNumber",
        "headshot",
        "isHome",
        "shootsCatches",
    ]
    available_cols = [col for col in keep_cols if col in roster_df.columns]
    if available_cols == ["playerId"]:
        return roster_df[available_cols].drop_duplicates(subset=["playerId"])
    return roster_df[available_cols].drop_duplicates(subset=["playerId"])


def join_tracking_with_pbp(
    tracking_df: pd.DataFrame,
    pbp_df: pd.DataFrame,
    columns: list[str] | None = None,
) -> pd.DataFrame:
    """Join replay tracking rows back to a play-by-play table by ``eventId``."""
    if tracking_df.empty:
        return tracking_df.copy()

    tracking = tracking_df.copy()
    pbp = pbp_df.copy()
    if "eventId" not in tracking.columns and "event_id" in tracking.columns:
        tracking = tracking.rename(columns={"event_id": "eventId"})
    if "eventId" not in pbp.columns and "event_id" in pbp.columns:
        pbp = pbp.rename(columns={"event_id": "eventId"})

    if "eventId" not in tracking.columns:
        raise ValueError("tracking_df must contain 'eventId' to join with play-by-play")
    if "eventId" not in pbp.columns:
        raise ValueError("pbp_df must contain 'eventId' to join with replay tracking")

    if columns is None:
        pbp_cols = list(pbp.columns)
    else:
        pbp_cols = ["eventId", *[col for col in columns if col != "eventId" and col in pbp.columns]]
    pbp_cols = list(dict.fromkeys(pbp_cols))

    join_df = pbp[pbp_cols].drop_duplicates(subset=["eventId"])
    merged = tracking.merge(join_df, on="eventId", how="left")
    if "event_id" in tracking_df.columns and "eventId" in merged.columns:
        merged = merged.rename(columns={"eventId": "event_id"})
    return merged


def summarize_tracking_df(tracking_df: pd.DataFrame) -> pd.DataFrame:
    """Summarize a goal replay clip to one row per tracked entity."""
    if tracking_df.empty:
        return pd.DataFrame()

    df = tracking_df.copy()
    if "timeStamp" not in df.columns and "time_stamp" in df.columns:
        df = df.rename(columns={"time_stamp": "timeStamp"})
    if "playerId" not in df.columns and "player_id" in df.columns:
        df = df.rename(columns={"player_id": "playerId"})
    if "fullName" not in df.columns and "full_name" in df.columns:
        df = df.rename(columns={"full_name": "fullName"})
    if "positionCode" not in df.columns and "position_code" in df.columns:
        df = df.rename(columns={"position_code": "positionCode"})
    if "sweaterNumber" not in df.columns and "sweater_number" in df.columns:
        df = df.rename(columns={"sweater_number": "sweaterNumber"})

    required = {"entity_id", "timeStamp", "rink_x", "rink_y"}
    missing = required.difference(df.columns)
    if missing:
        missing_cols = ", ".join(sorted(missing))
        raise ValueError(f"tracking_df is missing required columns: {missing_cols}")

    df = df.sort_values(["entity_id", "timeStamp"]).copy()
    goal_timestamp = pd.to_numeric(df["timeStamp"], errors="coerce").max()

    group = df.groupby("entity_id", sort=False)
    summary = pd.DataFrame({
        "entity_id": group.size().index,
        "framesTracked": group.size().to_numpy(),
        "startTimeStamp": group["timeStamp"].first().to_numpy(),
        "endTimeStamp": group["timeStamp"].last().to_numpy(),
        "startRinkX": group["rink_x"].first().to_numpy(),
        "startRinkY": group["rink_y"].first().to_numpy(),
        "endRinkX": group["rink_x"].last().to_numpy(),
        "endRinkY": group["rink_y"].last().to_numpy(),
    })

    summary["duration"] = (
        pd.to_numeric(summary["endTimeStamp"], errors="coerce")
        - pd.to_numeric(summary["startTimeStamp"], errors="coerce")
    )
    summary["netDx"] = pd.to_numeric(summary["endRinkX"], errors="coerce") - pd.to_numeric(summary["startRinkX"], errors="coerce")
    summary["netDy"] = pd.to_numeric(summary["endRinkY"], errors="coerce") - pd.to_numeric(summary["startRinkY"], errors="coerce")
    summary["netDistance"] = np.hypot(summary["netDx"], summary["netDy"])

    dx = df.groupby("entity_id", sort=False)["rink_x"].diff().fillna(0.0)
    dy = df.groupby("entity_id", sort=False)["rink_y"].diff().fillna(0.0)
    step_distance = pd.Series(np.hypot(dx.to_numpy(), dy.to_numpy()), index=df.index)
    distance_by_entity = step_distance.groupby(df["entity_id"], sort=False).sum()
    summary["distanceTravelled"] = summary["entity_id"].map(distance_by_entity)

    if "speed" in df.columns:
        summary["maxSpeed"] = summary["entity_id"].map(group["speed"].max())
        summary["meanSpeed"] = summary["entity_id"].map(group["speed"].mean())

    passthrough_cols = [
        "playerId",
        "fullName",
        "firstName",
        "lastName",
        "positionCode",
        "sweaterNumber",
        "teamId",
        "entityTeam",
        "entityTeamSide",
        "entityZone",
        "eventId",
        "eventType",
        "eventTeam",
        "eventTeamSide",
        "eventTeamZone",
        "period",
        "timeInPeriod",
        "game_seconds",
        "goalReplayUrl",
        "gameId",
        "gameDate",
    ]
    for col in passthrough_cols:
        if col in df.columns:
            summary[col] = summary["entity_id"].map(group[col].first())

    if "fullName" in summary.columns:
        split = summary["fullName"].str.split(" ", n=1, expand=True)
        if "firstName" not in summary.columns:
            summary["firstName"] = split[0]
        if "lastName" not in summary.columns:
            summary["lastName"] = split[1] if 1 in split.columns else None

    if pd.notna(goal_timestamp):
        start_ts = pd.to_numeric(summary["startTimeStamp"], errors="coerce")
        end_ts = pd.to_numeric(summary["endTimeStamp"], errors="coerce")
        time_scale = _infer_tracking_time_scale(pd.to_numeric(df["timeStamp"], errors="coerce"))
        summary["timeToGoalStart"] = (goal_timestamp - start_ts) / time_scale
        summary["timeToGoalEnd"] = (goal_timestamp - end_ts) / time_scale

    return summary


def _infer_tracking_time_scale(timestamps: pd.Series) -> float:
    valid = timestamps.dropna().sort_values()
    if len(valid) < 2:
        return 1.0
    median_step = valid.diff().dropna().median()
    if pd.isna(median_step):
        return 1.0
    return 1000.0 if median_step >= 10 else 1.0


# ============================================================================
# Player Stats Transformations
# ============================================================================

def transform_stats(players: list, league: LeagueType, position: str) -> pd.DataFrame:
    """Transform player stats to standard format."""
    if not players:
        return pd.DataFrame()

    df = pd.DataFrame(players)

    # Standardize column names
    df = _standardize_stat_columns(df, league, position)

    # Add metadata
    df['league'] = league.upper()
    df['position_group'] = position

    return df


def _standardize_stat_columns(df: pd.DataFrame, league: str, position: str) -> pd.DataFrame:
    """Standardize stat column names."""
    # Common renames
    rename_map = {
        'player_id': 'playerId',
        'first_name': 'firstName',
        'last_name': 'lastName',
        'jersey_number': 'jerseyNumber',
        'gp': 'gamesPlayed',
        'plus_minus': 'plusMinus',
        'pim': 'penaltyMinutes',
        'ppg': 'powerPlayGoals',
        'shg': 'shorthandedGoals',
        'gwg': 'gameWinningGoals',
    }

    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    return df


# ============================================================================
# Helper Functions
# ============================================================================


def _time_to_seconds_vectorized(series: pd.Series) -> pd.Series:
    """Vectorised conversion of a Series of 'MM:SS' or 'HH:MM:SS' strings to seconds.

    Up to 50x faster than row-wise .apply(_time_to_seconds) for large games.
    Mixed formats within the same series are handled correctly.
    """
    s = series.astype(str)
    colon_count = s.str.count(':')

    # MM:SS path (most common)
    mm_ss = colon_count.eq(1)
    parts_2 = s.str.split(':', expand=True, n=1)
    result_2 = (
        pd.to_numeric(parts_2[0], errors='coerce') * 60
        + pd.to_numeric(parts_2[1], errors='coerce')
    )

    # HH:MM:SS path (some HockeyTech events)
    hh_mm_ss = colon_count.eq(2)
    parts_3 = s.str.split(':', expand=True, n=2)
    # Column 2 may not exist if no HH:MM:SS rows are present in the series
    p3_0 = pd.to_numeric(parts_3[0], errors='coerce')
    p3_1 = pd.to_numeric(parts_3[1], errors='coerce')
    p3_2 = pd.to_numeric(
        parts_3[2] if 2 in parts_3.columns
        else pd.Series(0, index=parts_3.index),
        errors='coerce',
    )
    result_3 = p3_0 * 3600 + p3_1 * 60 + p3_2

    result = pd.Series(pd.NA, index=series.index, dtype='Float64')
    result = result.where(~mm_ss, result_2)
    result = result.where(~hh_mm_ss, result_3)

    # Warn on rows that couldn't be parsed
    bad = series.notna() & ~mm_ss & ~hh_mm_ss & series.astype(str).ne('None').ne('nan')
    if bad.any():
        for val in series[bad].unique():
            LOG.warning("Unrecognised time format (expected MM:SS or HH:MM:SS): %r", val)

    return result


def _time_to_seconds(time_str: str | None) -> int | None:
    """Convert MM:SS or HH:MM:SS to seconds (scalar, used outside DataFrames).

    HockeyTech feeds mix both formats in the same game; e.g. faceoff events
    use '19:08' while some goal events use '00:19:08'.
    """
    if not time_str or not isinstance(time_str, str):
        return None
    try:
        parts = time_str.split(':')
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        LOG.warning(
            "Unrecognised time format (expected MM:SS or HH:MM:SS): %r",
            time_str,
        )
        return None
    except Exception:
        LOG.warning("Failed to parse time string: %r", time_str)
        return None


def _flatten_player_objects(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten nested player objects (AHL/PWHL).

    scoredBy is an alternate field name for the goal scorer used by some
    seasons/leagues; both map to scorer* output columns so downstream code
    only needs to reference one name.  scorer* values from the explicit
    'scorer' field take precedence; scoredBy fills any remaining NaNs.
    """
    # source field → output prefix ('scoredBy' aliases to 'scorer')
    field_map = {
        'shooter': 'shooter',
        'goalie': 'goalie',
        'scorer': 'scorer',
        'scoredBy': 'scorer',
    }

    attrs = [('id', 'Id'), ('firstName', 'FirstName'),
             ('lastName', 'LastName'), ('jerseyNumber', 'JerseyNumber')]

    for field, prefix in field_map.items():
        if field not in df.columns:
            continue
        for attr, suffix in attrs:
            col = f'{prefix}{suffix}'
            vals = df[field].apply(
                lambda x, a=attr: x.get(a) if isinstance(x, dict) else None
            )
            if col not in df.columns:
                df[col] = vals
            else:
                df[col] = df[col].fillna(vals)

    return df


def _drop_internal_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Drop columns that are internal, redundant, or object-valued after transformation.

    Columns removed:
    - ``details`` / ``periodDescriptor``: nested NHL API payloads already
      expanded into first-class columns.
    - ``shooter`` / ``goalie`` / ``scorer`` / ``scoredBy``: nested HockeyTech
      player payloads already expanded into ID/name columns.
    - ``player`` / ``goal_scorer`` / ``assist*_player`` / ``hitter``: nested
      HockeyTech player payloads already represented by player/team ID columns.
    - ``time_formatted``: duplicate of ``time`` in "M:SS" format.
    - ``location_set``: boolean flag made redundant by ``x``/``y`` presence.
    - ``player_home`` / ``player_visitor``: full player-dict objects whose IDs
      are already extracted to ``home_player_id`` / ``visitor_player_id``.
    - ``goalie_in_info`` / ``goalie_out_info``: full player-dict objects whose
      IDs are already in ``goalie_in_id`` / ``goalie_out_id``.
    - ``player_penalized_info`` / ``player_served_info``: same pattern; IDs
      are in ``player_id`` / ``player_served``.

    Uses ``errors='ignore'`` so this is safe for all leagues, including NHL
    feeds where these columns never appear.
    """
    return df.drop(
        columns=[
            "details",
            "periodDescriptor",
            "shooter",
            "goalie",
            "scorer",
            "scoredBy",
            "player",
            "goal_scorer",
            "assist1_player",
            "assist2_player",
            "hitter",
            "time_formatted",
            "location_set",
            "player_home",
            "player_visitor",
            "goalie_in_info",
            "goalie_out_info",
            "player_penalized_info",
            "player_served_info",
        ],
        errors="ignore",
    )


def _expand_on_ice(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Expand on-ice player arrays to columns."""
    if col not in df.columns:
        return df

    # Get max players without relying on pandas reductions over object values.
    # Some HockeyTech payloads/cache states can contain sentinel objects such as
    # numpy._NoValue; those are not list values and must not be coerced to int.
    lengths = [len(value) if isinstance(value, list) else 0 for value in df[col]]
    max_players = max(lengths, default=0)

    for i in range(max_players):
        df[f'{col}Player{i+1}Id'] = df[col].apply(
            lambda x, _i=i: (
                # AHL/PWHL use 'id'; OHL/WHL/QMJHL use 'player_id'
                (x[_i].get('player_id') or x[_i].get('id'))
                if isinstance(x, list) and _i < len(x)
                and isinstance(x[_i], dict)
                else None
            )
        )

    return df
