"""Legacy NHL matrix, combo, and xG analytics extracted from the historical engine."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from itertools import combinations

import numpy as np
import pandas as pd

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(_PKG_DIR, "models", "xgboost_xG_model1.json")
FEAT_PATH = os.path.join(_PKG_DIR, "models", "xgboost_xG_features1.pkl")

BASE_NUM = [
    "distanceFromGoal", "angle_signed", "x_norm", "y_norm",
    "Per", "timeInPeriodSec", "timeRemainingSec",
    "strengthDiff", "scoreDiff", "timeDiff",
    "shooterSkaters", "defendingSkaters",
    "previousEventSameTeam",
    "previousEventDistanceFromGoal", "previousEventAngleSigned", "previousEventXNorm", "previousEventYNorm",
    "shotType", "strength", "isRebound", "isHome", "shootEmptyNet",
    "previousEvent",
]
BASE_BOOL = ["isRebound", "isHome", "shootEmptyNet", "previousEventSameTeam"]
CAT_COLS = ["shotType", "strength", "previousEvent"]
EVENTS_FOR_XG = ["GOAL", "SHOT", "MISS"]

_EVENTTYPE_TO_LEGACY_EVENT = {
    "on": "ON",
    "off": "OFF",
    "goal": "GOAL",
    "shot-on-goal": "SHOT",
    "missed-shot": "MISS",
    "blocked-shot": "BLOCK",
    "faceoff": "FAC",
    "hit": "HIT",
    "giveaway": "GIVE",
    "takeaway": "TAKE",
    "penalty": "PENL",
    "stoppage": "STOP",
    "period-start": "PSTR",
    "period-end": "PEND",
    "game-start": "PGSTR",
    "game-end": "GEND",
}

_SNAKE_TO_INTERNAL_COLUMNS = {
    "event_type": "eventType",
    "event_team": "eventTeam",
    "home_team": "homeTeam",
    "away_team": "awayTeam",
    "home_score": "homeScore",
    "away_score": "awayScore",
    "time_in_period": "timeInPeriod",
    "time_remaining": "timeRemaining",
    "elapsed_time": "elapsedTime",
    "event_number": "eventNumber",
    "event_id": "eventId",
    "player1_id": "player1Id",
    "player1_name": "player1Name",
    "player2_id": "player2Id",
    "player2_name": "player2Name",
    "player3_id": "player3Id",
    "player3_name": "player3Name",
    "is_goalie": "isGoalie",
    "is_home": "isHome",
    "team_id": "teamId",
    "position_code": "positionCode",
    "game_strength": "gameStrength",
    "detailed_game_strength": "detailedGameStrength",
}


def _ensure_legacy_event_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Backfill legacy NHL analytics aliases from canonical game_pbp() columns.

    The long-term direction is canonical `eventType` / `period` / `timeInPeriod`,
    but the older analytics functions still use `Event` / `Per` / `Time`
    internally. This helper keeps those functions compatible without forcing
    callers to preserve the legacy names.
    """
    out = df.copy()
    for snake, internal in _SNAKE_TO_INTERNAL_COLUMNS.items():
        if internal not in out.columns and snake in out.columns:
            out[internal] = out[snake]
    if "Event" not in out.columns and "eventType" in out.columns:
        event_type = out["eventType"].fillna("").astype(str).str.lower()
        out["Event"] = event_type.map(_EVENTTYPE_TO_LEGACY_EVENT).fillna(event_type.str.upper())
    if "Per" not in out.columns and "period" in out.columns:
        out["Per"] = pd.to_numeric(out["period"], errors="coerce").astype("Int64")
    if "Time" not in out.columns and "timeInPeriod" in out.columns:
        out["Time"] = out["timeInPeriod"]
    return out

def seconds_matrix(df: pd.DataFrame, shifts: pd.DataFrame) -> pd.DataFrame:
    """Boolean on-ice matrix by second.

    Index (MultiIndex): player1Id, player1Name, isHome, teamId, eventTeam,
                        isGoalie, positionCode
    Columns: 0..max_sec-1 (seconds)

    Vectorised implementation: uses numpy integer-range broadcasting instead
    of row-wise Python loops, giving ~50x speedup at season scale.
    """
    df = _ensure_legacy_event_columns(df)
    game_length = int(pd.to_numeric(df["elapsedTime"], errors="coerce").max())
    base = (
        df.query("Event in ['ON','OFF']")[[
            "player1Id", "player1Name", "isHome", "teamId", "eventTeam",
            "elapsedTime", "Event", "isGoalie", "period",
        ]]
        .assign(
            elapsedTime=lambda x: pd.to_numeric(
                x["elapsedTime"], errors="coerce"
            ).astype("Int32")
        )
        .sort_values(["player1Id", "elapsedTime", "period"])
    )

    intervals = (
        base.assign(
            endTime=lambda x: x.groupby(
                ["player1Id", "player1Name", "isHome",
                 "teamId", "eventTeam", "isGoalie"]
            )["elapsedTime"].transform(
                lambda s: s.shift(-1).fillna(game_length)
            )
        )
        .query("Event == 'ON'")
        .merge(
            shifts[["playerId", "positionCode"]]
            .drop_duplicates()
            .rename(columns={"playerId": "player1Id"}),
            on="player1Id",
            how="left",
        )
    )

    idx_cols = [
        "player1Id", "player1Name", "isHome", "teamId",
        "eventTeam", "isGoalie", "positionCode",
    ]
    player_index = (
        intervals[idx_cols].drop_duplicates().set_index(idx_cols).sort_index().index
    )
    max_sec = int(intervals["endTime"].max())

    # Build a numpy boolean array and fill via vectorised interval indexing.
    # Each row i corresponds to one player; we set columns [start_i, end_i)
    # to True using a boolean mask built with np.arange broadcasting.
    n_players = len(player_index)
    arr = np.zeros((n_players, max_sec), dtype=bool)

    # Map each MultiIndex key to its row position
    key_to_row: dict = {key: i for i, key in enumerate(player_index)}

    starts = pd.to_numeric(intervals["elapsedTime"], errors="coerce").fillna(0).astype(int)
    ends   = pd.to_numeric(intervals["endTime"],     errors="coerce").fillna(0).astype(int)
    keys   = list(zip(
        intervals["player1Id"],
        intervals["player1Name"],
        intervals["isHome"],
        intervals["teamId"],
        intervals["eventTeam"],
        intervals["isGoalie"],
        intervals["positionCode"],
        strict=False,
    ))

    sec_idx = np.arange(max_sec)
    for (key, start, end) in zip(keys, starts, ends, strict=False):
        row = key_to_row.get(key)
        if row is None or end <= start:
            continue
        arr[row] |= (sec_idx >= start) & (sec_idx < end)

    return pd.DataFrame(arr, index=player_index, columns=range(max_sec), dtype=bool)

def strengths_by_second(matrix_df: pd.DataFrame, sep: str = "v", star: str = "*") -> pd.DataFrame:
    """
    Returns per-second table with the exact fields you asked for:
      home_sktrs_count, away_sktrs_count,
      home_goalies_count, away_goalies_count,
      home_strength, away_strength,
      team_str_home, team_str_away
    """
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool)
    is_goalie = matrix_df.index.get_level_values("isGoalie").astype(bool)

    # skater counts (exclude goalies)
    home_sktrs_count = matrix_df[~is_goalie & is_home].sum(axis=0).astype("Int16")
    away_sktrs_count = matrix_df[~is_goalie & ~is_home].sum(axis=0).astype("Int16")

    # goalie counts
    home_goalies_count = matrix_df[is_goalie & is_home].sum(axis=0).astype("Int8")
    away_goalies_count = matrix_df[is_goalie & ~is_home].sum(axis=0).astype("Int8")

    # side strings: skater count + '*' if that side has 0 goalies
    home_strength = home_sktrs_count.astype(str).mask(home_goalies_count.eq(0), home_sktrs_count.astype(str) + star)
    away_strength = away_sktrs_count.astype(str).mask(away_goalies_count.eq(0), away_sktrs_count.astype(str) + star)

    # team-oriented strings
    team_str_home = home_strength.str.cat(away_strength, sep=sep)  # for HOME players
    team_str_away = away_strength.str.cat(home_strength, sep=sep)  # for AWAY players

    out = pd.DataFrame({
        "home_sktrs_count": home_sktrs_count,
        "away_sktrs_count": away_sktrs_count,
        "home_goalies_count": home_goalies_count,
        "away_goalies_count": away_goalies_count,
        "home_strength": home_strength,
        "away_strength": away_strength,
        "team_str_home": team_str_home,
        "team_str_away": team_str_away,
    })
    out.index.name = "second"
    return out



# ============================================================
# 2) Player TOI by (player-perspective) strength
# ============================================================
def toi_by_strength_all(matrix_df: pd.DataFrame, strengths_df: pd.DataFrame, in_seconds: bool = False) -> pd.DataFrame:
    """
    For every player: total TOI by the strength string from THEIR team perspective.
    Output columns: [player-index-levels...], Strength, time_on_ice
    """
    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()

    # choose proper per-second label for each side
    # (map columns 'team_str_home' or 'team_str_away' onto seconds)
    sec_label_home = strengths_df["team_str_home"]
    sec_label_away = strengths_df["team_str_away"]

    results = []
    for (i, row) in enumerate(matrix_df.itertuples(index=True, name=None)):
        idx = row[0]                 # MultiIndex key
        on  = np.asarray(row[1:], dtype=bool)  # boolean seconds for this player

        # decide side
        player_is_home = is_home[i]
        labels = sec_label_home if player_is_home else sec_label_away

        counts = pd.Series(labels[on]).value_counts()
        counts.name = idx
        results.append(counts)

    out = pd.DataFrame(results).fillna(0)
    if not in_seconds:
        out = out / 60.0
    out.index.names = idx_names
    out = out.reset_index().melt(
        id_vars=idx_names, var_name="Strength", value_name="time_on_ice"
    )
    return out


def _stack_all_columns_to_series(df: pd.DataFrame) -> pd.Series:
    try:
        return df.stack(df.columns.names, future_stack=True)
    except TypeError:
        return df.stack(list(range(df.columns.nlevels)))

def _square_to_long(co: np.ndarray, idx: pd.MultiIndex, right_prefix: str) -> pd.DataFrame:
    co_df = pd.DataFrame(co, index=idx, columns=idx)
    ser = _stack_all_columns_to_series(co_df)
    ser = ser[ser > 0]
    if ser.empty:
        return pd.DataFrame(columns=list(idx.names) + [f"{right_prefix}_{n}" for n in idx.names] + ["TOI_sec"])
    ser.index = ser.index.set_names(list(idx.names) + [f"{right_prefix}_{n}" for n in idx.names])
    return ser.rename("TOI_sec").reset_index()

def _rect_to_long(cross: np.ndarray, left_idx: pd.MultiIndex, right_idx: pd.MultiIndex, right_prefix: str) -> pd.DataFrame:
    df = pd.DataFrame(cross, index=left_idx, columns=right_idx)
    ser = _stack_all_columns_to_series(df)
    ser = ser[ser > 0]
    if ser.empty:
        return pd.DataFrame(columns=list(left_idx.names) + [f"{right_prefix}_{n}" for n in right_idx.names] + ["TOI_sec"])
    ser.index = ser.index.set_names(list(left_idx.names) + [f"{right_prefix}_{n}" for n in right_idx.names])
    return ser.rename("TOI_sec").reset_index()



def shared_toi_teammates_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,
    *,
    in_seconds: bool = False,
) -> pd.DataFrame:
    """
    Output columns: [player-index...], [tm_* index...], Strength, TOI
    Strength is team-oriented:
      - Home players use strengths_df['team_str_home']
      - Away players use strengths_df['team_str_away']
    Goalies ARE included in pairs and seconds.
    """
    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    all_rows  = np.ones(len(matrix_df), dtype=bool)

    pieces = []

    # HOME players → group seconds by team_str_home
    rows = all_rows & is_home
    if np.any(rows):
        r_idx = matrix_df.index[rows]
        groups = strengths_df["team_str_home"].dropna().groupby(strengths_df["team_str_home"]).groups
        for s, sec_idx in groups.items():
            secs = list(sec_idx)
            if not secs: continue
            M = matrix_df.loc[rows, secs].to_numpy(dtype=np.uint8)
            co = M @ M.T
            np.fill_diagonal(co, 0)
            if co.sum() == 0: continue
            long = _square_to_long(co, r_idx, right_prefix="tm")
            long["Strength"] = s
            pieces.append(long)

    # AWAY players → group seconds by team_str_away
    rows = all_rows & (~is_home)
    if np.any(rows):
        r_idx = matrix_df.index[rows]
        groups = strengths_df["team_str_away"].dropna().groupby(strengths_df["team_str_away"]).groups
        for s, sec_idx in groups.items():
            secs = list(sec_idx)
            if not secs: continue
            M = matrix_df.loc[rows, secs].to_numpy(dtype=np.uint8)
            co = M @ M.T
            np.fill_diagonal(co, 0)
            if co.sum() == 0: continue
            long = _square_to_long(co, r_idx, right_prefix="tm")
            long["Strength"] = s
            pieces.append(long)

    if not pieces:
        cols = idx_names + [f"tm_{n}" for n in idx_names] + ["Strength","TOI"]
        return pd.DataFrame(columns=cols)

    res = pd.concat(pieces, ignore_index=True)
    res["TOI"] = res.pop("TOI_sec") if in_seconds else (res.pop("TOI_sec")/60.0)
    order = idx_names + [f"tm_{n}" for n in idx_names] + ["Strength","TOI"]
    for nm in order:
        if nm not in res.columns: res[nm] = pd.Series(dtype="object")
    return res[order]


def shared_toi_opponents_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,
    *,
    in_seconds: bool = False,
) -> pd.DataFrame:
    """
    Output columns: [player-index...], [opp_* index...], playerStrength, oppStrength, TOI
    Goalies included.
    """
    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    all_rows  = np.ones(len(matrix_df), dtype=bool)

    # pair both team strings per second
    pair_series = pd.Series(
        list(zip(strengths_df["team_str_home"], strengths_df["team_str_away"], strict=False)),
        index=strengths_df.index
    )
    groups = {k: idxs for k, idxs in pair_series.groupby(pair_series).groups.items()
              if pd.notna(k[0]) and pd.notna(k[1])}

    pieces = []
    rows_home = all_rows & is_home
    rows_away = all_rows & (~is_home)

    for (home_label, away_label), sec_idx in groups.items():
        secs = list(sec_idx)
        if not secs or not (np.any(rows_home) and np.any(rows_away)):
            continue
        Mh = matrix_df.loc[rows_home, secs].to_numpy(dtype=np.uint8)
        Ma = matrix_df.loc[rows_away, secs].to_numpy(dtype=np.uint8)
        cross = Mh @ Ma.T
        if cross.sum() == 0:
            continue

        # Home perspective
        long1 = _rect_to_long(cross, matrix_df.index[rows_home], matrix_df.index[rows_away], right_prefix="opp")
        long1["playerStrength"] = home_label
        long1["oppStrength"]    = away_label
        pieces.append(long1)

        # Away perspective
        long2 = _rect_to_long(cross.T, matrix_df.index[rows_away], matrix_df.index[rows_home], right_prefix="opp")
        long2["playerStrength"] = away_label
        long2["oppStrength"]    = home_label
        pieces.append(long2)

    if not pieces:
        cols = idx_names + [f"opp_{n}" for n in idx_names] + ["playerStrength","oppStrength","TOI"]
        return pd.DataFrame(columns=cols)

    res = pd.concat(pieces, ignore_index=True)
    res["TOI"] = res.pop("TOI_sec") if in_seconds else (res.pop("TOI_sec")/60.0)
    order = idx_names + [f"opp_{n}" for n in idx_names] + ["playerStrength","oppStrength","TOI"]
    for nm in order:
        if nm not in res.columns: res[nm] = pd.Series(dtype="object")
    return res[order]

# --- small utilities ---------------------------------------------------------
def _expand_mi_tuple(mi_tuple, names, prefix):
    """Expand a MultiIndex tuple -> dict of {f'{prefix}_{name}': value}."""
    return {f"{prefix}_{n}": v for n, v in zip(names, mi_tuple, strict=False)}

def _mk_rows_df(keys, counts, idx_names, member_prefix="p"):
    """
    keys: list of (Strength, (rowpos1,rowpos2,...)) ; counts: seconds
    returns long dataframe with p1_*, p2_*, ... + Strength + TOI
    """
    rows = []
    for (strength, combo_pos), sec in zip(keys, counts, strict=False):
        row = {"Strength": strength, "TOI_sec": sec}
        for k, pos in enumerate(combo_pos, start=1):
            row.update(_expand_mi_tuple(pos, idx_names, f"{member_prefix}{k}"))
        rows.append(row)
    return pd.DataFrame(rows)

# --- 1) TEAMMATE COMBOS (same side) -----------------------------------------
def combos_teammates_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,           # from strengths_by_second(...)
    *,
    N: int = 3,
    include_goalies: bool = False,        # combos are usually skaters; set True to allow goalies in combos
    in_seconds: bool = False,
    min_seconds: int = 1,                 # drop combos with less TOI than this (in seconds)
) -> pd.DataFrame:
    """
    Returns one row per N-player same-side combo per team-strength:
      p1_*, p2_*, ... pN_* (player bio from matrix index), Strength, TOI

    Strength is **from that team's perspective**:
      - home seconds use strengths_df['team_str_home']
      - away seconds use strengths_df['team_str_away']
    """
    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    is_goalie = matrix_df.index.get_level_values("isGoalie").astype(bool).to_numpy()

    # choose rows to consider for combos
    row_mask_home = (is_home)   & (include_goalies | (~is_goalie))
    row_mask_away = (~is_home)  & (include_goalies | (~is_goalie))

    out_keys, out_counts = [], []

    # --- HOME side
    if row_mask_home.any():
        M  = matrix_df.loc[row_mask_home]            # players x secs
        Mi = matrix_df.index[row_mask_home]
        sec_groups = strengths_df["team_str_home"].dropna().groupby(strengths_df["team_str_home"]).groups
        # precompute boolean numpy for speed
        M_np = M.to_numpy(dtype=bool)
        for label, secs_idx in sec_groups.items():
            secs = np.fromiter(secs_idx, dtype=int)
            if secs.size == 0:
                continue
            sub = M_np[:, secs]                       # P x T'
            # iterate seconds: build combos from active players
            counts = {}
            for t in range(sub.shape[1]):
                on = np.flatnonzero(sub[:, t])
                if on.size < N:
                    continue
                for combo in combinations(on.tolist(), N):
                    # represent combo as tuple of MultiIndex tuples (for stable identity)
                    combo_key = tuple(Mi[i] for i in combo)
                    counts[combo_key] = counts.get(combo_key, 0) + 1
            # push to output
            for combo_key, sec in counts.items():
                if sec >= min_seconds:
                    out_keys.append((label, combo_key))
                    out_counts.append(sec)

    # --- AWAY side
    if row_mask_away.any():
        M  = matrix_df.loc[row_mask_away]
        Mi = matrix_df.index[row_mask_away]
        M_np = M.to_numpy(dtype=bool)
        sec_groups = strengths_df["team_str_away"].dropna().groupby(strengths_df["team_str_away"]).groups
        for label, secs_idx in sec_groups.items():
            secs = np.fromiter(secs_idx, dtype=int)
            if secs.size == 0:
                continue
            sub = M_np[:, secs]
            counts = {}
            for t in range(sub.shape[1]):
                on = np.flatnonzero(sub[:, t])
                if on.size < N:
                    continue
                for combo in combinations(on.tolist(), N):
                    combo_key = tuple(Mi[i] for i in combo)
                    counts[combo_key] = counts.get(combo_key, 0) + 1
            for combo_key, sec in counts.items():
                if sec >= min_seconds:
                    out_keys.append((label, combo_key))
                    out_counts.append(sec)

    if not out_keys:
        # build empty frame with the expected columns
        cols = []
        for k in range(1, N+1):
            cols += [f"p{k}_{n}" for n in idx_names]
        cols += ["Strength", "TOI"]
        return pd.DataFrame(columns=cols)

    df = _mk_rows_df(out_keys, out_counts, idx_names, member_prefix="p")
    df["TOI"] = df.pop("TOI_sec") if in_seconds else (df.pop("TOI_sec")/60.0)
    # column order
    ordered = []
    for k in range(1, N+1):
        ordered += [f"p{k}_{n}" for n in idx_names]
    ordered += ["Strength", "TOI"]
    return df[ordered].sort_values(["Strength","TOI"], ascending=[True, False]).reset_index(drop=True)

# --- 2) OPPONENT COMBOS (vs each player) ------------------------------------
def combos_opponents_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,           # from strengths_by_second(...)
    *,
    N: int = 2,
    include_goalies: bool = False,        # usually False (opponent skater combos)
    in_seconds: bool = False,
    min_seconds: int = 1,
) -> pd.DataFrame:
    """
    For every player, returns the TOI he shared with **N opponents at once** per strength.
    Columns:
      player_* (bio), opp1_* … oppN_* (bio), Strength, TOI

    Strength is from the **player's team perspective**:
      - home player → strengths_df['team_str_home']
      - away player → strengths_df['team_str_away']
    """
    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    is_goalie = matrix_df.index.get_level_values("isGoalie").astype(bool).to_numpy()

    # masks
    player_rows_home = is_home
    player_rows_away = ~is_home

    opp_rows_home = (~is_home) & (include_goalies | (~is_goalie))   # opponents for HOME players are AWAY rows
    opp_rows_away = ( is_home) & (include_goalies | (~is_goalie))   # opponents for AWAY players are HOME rows

    # numpy views
    M_all   = matrix_df.to_numpy(dtype=bool)
    idx_all = matrix_df.index

    out_rows = []

    # Helper to process one side
    def _process_side(player_mask, opp_mask, label_series):
        P_idx = np.flatnonzero(player_mask)
        O_idx = np.flatnonzero(opp_mask)
        if P_idx.size == 0 or O_idx.size == 0:
            return
        # split matrices
        M_players = M_all[P_idx, :]    # P x T
        M_opps    = M_all[O_idx, :]    # O x T

        # group seconds by strength label
        groups = label_series.dropna().groupby(label_series).groups
        for label, secs_idx in groups.items():
            secs = np.fromiter(secs_idx, dtype=int)
            if secs.size == 0:
                continue
            P_sub = M_players[:, secs]            # P x T'
            O_sub = M_opps[:, secs]               # O x T'
            # precompute opponent presence per second → combinations once per second,
            # then attribute those seconds to every present player.
            for t in range(P_sub.shape[1]):
                opp_on = np.flatnonzero(O_sub[:, t])
                if opp_on.size < N:
                    continue
                opp_combos = list(combinations(opp_on.tolist(), N))
                if not opp_combos:
                    continue
                ply_on = np.flatnonzero(P_sub[:, t])
                if ply_on.size == 0:
                    continue
                for p in ply_on:
                    p_key  = idx_all[P_idx[p]]
                    for comb in opp_combos:
                        opp_keys = tuple(idx_all[O_idx[c]] for c in comb)
                        out_rows.append((label, p_key, opp_keys))

    # home and away perspectives
    _process_side(player_rows_home, opp_rows_home, strengths_df["team_str_home"])
    _process_side(player_rows_away, opp_rows_away, strengths_df["team_str_away"])

    if not out_rows:
        cols = [f"player_{n}" for n in idx_names]
        for k in range(1, N+1):
            cols += [f"opp{k}_{n}" for n in idx_names]
        cols += ["Strength", "TOI"]
        return pd.DataFrame(columns=cols)

    # aggregate seconds
    # key: (Strength, player_mi_tuple, opp_combo_mi_tuple)
    c = Counter(out_rows)  # each occurrence is 1 second
    keys, secs = zip(*c.items(), strict=False)

    # build rows
    records = []
    for (label, player_mi, opp_combo_mi), sec in zip(keys, secs, strict=False):
        row = {"Strength": label, "TOI_sec": sec}
        row.update(_expand_mi_tuple(player_mi, idx_names, "player"))
        for k, mi in enumerate(opp_combo_mi, start=1):
            row.update(_expand_mi_tuple(mi, idx_names, f"opp{k}"))
        records.append(row)

    df = pd.DataFrame.from_records(records)
    # units / order
    df["TOI"] = df.pop("TOI_sec") if in_seconds else (df.pop("TOI_sec")/60.0)
    ordered = [f"player_{n}" for n in idx_names]
    for k in range(1, N+1):
        ordered += [f"opp{k}_{n}" for n in idx_names]
    ordered += ["Strength", "TOI"]
    # filter by min_seconds
    if not in_seconds and min_seconds > 1:
        df = df[df["TOI"]*60 >= min_seconds]
    elif in_seconds and min_seconds > 1:
        df = df[df["TOI"] >= min_seconds]
    return df[ordered].sort_values(["Strength","TOI"], ascending=[True, False]).reset_index(drop=True)


def _build_empty_cols(idx_names, n_team, m_opp):
    cols = [f"p{k}_{n}" for k in range(1, n_team+1) for n in idx_names]
    cols += [f"opp{k}_{n}" for k in range(1, m_opp+1) for n in idx_names]
    cols += ["Strength", "TOI"]
    return cols

# --- the general combo function ---------------------------------------------
def combo_toi_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,
    *,
    n_team: int = 2,                 # size of your-team combo
    m_opp: int  = 0,                 # size of opponent combo (0 = ignore opps)
    include_goalies_team: bool = False,
    include_goalies_opp: bool  = False,
    side: str = "both",              # "home", "away", or "both"
    in_seconds: bool = False,
    min_seconds: int = 1,
) -> pd.DataFrame:
    """
    Count seconds where an n_team-player combo (same side) was on-ice
    simultaneously with an m_opp-player combo (opposite side), grouped by
    the *team-perspective* strength label.

    Strength used:
      - For HOME combos -> strengths_df['team_str_home']
      - For AWAY  combos -> strengths_df['team_str_away']
    """
    assert side in {"home", "away", "both"}

    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    is_goalie = matrix_df.index.get_level_values("isGoalie").astype(bool).to_numpy()

    # team-side row masks
    team_home_mask = is_home & (include_goalies_team | (~is_goalie))
    team_away_mask = (~is_home) & (include_goalies_team | (~is_goalie))

    # opponent-side row masks
    opp_for_home_mask = (~is_home) & (include_goalies_opp | (~is_goalie))
    opp_for_away_mask = (is_home)  & (include_goalies_opp | (~is_goalie))

    # numpy views
    M_all   = matrix_df.to_numpy(dtype=bool)
    idx_all = matrix_df.index

    def _process(team_mask, opp_mask, label_series):
        # precompute indices
        T_idx = np.flatnonzero(team_mask)
        O_idx = np.flatnonzero(opp_mask)
        if T_idx.size == 0:
            return Counter()

        M_team = M_all[T_idx, :]                # T x S
        M_opp  = M_all[O_idx, :] if m_opp > 0 else None

        # seconds grouped by team-perspective strength
        groups = label_series.dropna().groupby(label_series).groups
        cnt = Counter()

        for label, sec_idx in groups.items():
            secs = np.fromiter(sec_idx, dtype=int)
            if secs.size == 0:
                continue

            T_sub = M_team[:, secs]             # T x S'
            O_sub = M_opp[:, secs] if m_opp > 0 else None

            # iterate seconds; make combos only from active players
            for t in range(T_sub.shape[1]):
                t_on = np.flatnonzero(T_sub[:, t])
                if t_on.size < n_team:
                    continue
                team_combos = list(combinations(t_on.tolist(), n_team))

                if m_opp == 0:
                    for tc in team_combos:
                        team_key = tuple(idx_all[T_idx[i]] for i in tc)
                        cnt[(label, team_key, ())] += 1
                else:
                    o_on = np.flatnonzero(O_sub[:, t])
                    if o_on.size < m_opp:
                        continue
                    opp_combos = list(combinations(o_on.tolist(), m_opp))
                    if not opp_combos:
                        continue
                    for tc in team_combos:
                        team_key = tuple(idx_all[T_idx[i]] for i in tc)
                        for oc in opp_combos:
                            opp_key = tuple(idx_all[O_idx[j]] for j in oc)
                            cnt[(label, team_key, opp_key)] += 1
        return cnt

    counts = Counter()

    if side in {"home", "both"}:
        counts.update(_process(team_home_mask, opp_for_home_mask, strengths_df["team_str_home"]))
    if side in {"away", "both"}:
        counts.update(_process(team_away_mask, opp_for_away_mask, strengths_df["team_str_away"]))

    if not counts:
        return pd.DataFrame(columns=_build_empty_cols(idx_names, n_team, m_opp))

    # materialize to rows
    records = []
    for (label, team_combo, opp_combo), secs in counts.items():
        if secs < min_seconds:
            continue
        row = {"Strength": label, "TOI_sec": secs}
        for k, mi in enumerate(team_combo, start=1):
            row.update(_expand_mi_tuple(mi, idx_names, f"p{k}"))
        for k, mi in enumerate(opp_combo, start=1):
            row.update(_expand_mi_tuple(mi, idx_names, f"opp{k}"))
        records.append(row)

    if not records:
        return pd.DataFrame(columns=_build_empty_cols(idx_names, n_team, m_opp))

    df = pd.DataFrame.from_records(records)

    # units + column order
    df["TOI"] = df.pop("TOI_sec") if in_seconds else (df.pop("TOI_sec")/60.0)

    order = []
    for k in range(1, n_team+1):
        order += [f"p{k}_{n}" for n in idx_names]
    for k in range(1, m_opp+1):
        order += [f"opp{k}_{n}" for n in idx_names]
    order += ["Strength", "TOI"]

    # ensure all expected columns exist (in case some positions never appear)
    for col in order:
        if col not in df.columns:
            df[col] = pd.Series(dtype="object")

    return df[order].sort_values(["Strength","TOI"], ascending=[True, False]).reset_index(drop=True)



def combo_shot_metrics_by_strength(
    matrix_df: pd.DataFrame,
    strengths_df: pd.DataFrame,
    pbp_df: pd.DataFrame,
    *,
    n_team: int = 2,
    m_opp: int  = 0,
    include_goalies_team: bool = False,
    include_goalies_opp: bool  = False,
    side: str = "both",
    include_toi: bool = True,
    toi_in_seconds: bool = False,         # if True, TOI values are seconds; else minutes
    precomputed_toi: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    One row per combo (team N + optional opponent M) per strength:
      p1_*,...,pN_*, [opp1_*,...,oppM_*], Strength,
      ShotsFor, ShotsAgainst, FenwickFor, FenwickAgainst, CorsiFor, CorsiAgainst,
      [TOI, rates/60, shares]
    """

    assert side in {"home", "away", "both"}

    idx_names = list(matrix_df.index.names)
    is_home   = matrix_df.index.get_level_values("isHome").astype(bool).to_numpy()
    is_goalie = matrix_df.index.get_level_values("isGoalie").astype(bool).to_numpy()

    team_home_mask = is_home   & (include_goalies_team | (~is_goalie))
    team_away_mask = (~is_home) & (include_goalies_team | (~is_goalie))
    opp_for_home_mask = (~is_home) & (include_goalies_opp | (~is_goalie))
    opp_for_away_mask = ( is_home)  & (include_goalies_opp | (~is_goalie))

    M = matrix_df.to_numpy(dtype=bool)
    _, S = M.shape
    idx_all = matrix_df.index

    H_team_idx = np.flatnonzero(team_home_mask)
    A_team_idx = np.flatnonzero(team_away_mask)
    H_opp_idx  = np.flatnonzero(opp_for_away_mask)  # home as opponents for away team
    A_opp_idx  = np.flatnonzero(opp_for_home_mask)  # away as opponents for home team

    # --- PBP: filter to attempts ---
    events = pbp_df.loc[pbp_df["Event"].isin(["SHOT","GOAL","MISS","BLOCK"]),
                        ["Event","elapsedTime","isHome"]].copy()
    events["sec"] = pd.to_numeric(events["elapsedTime"], errors="coerce")
    events = events[events["sec"].notna()]
    events["sec"] = events["sec"].astype("Int32").clip(lower=0, upper=S-1)

    evt_is_home  = events["isHome"].astype(int).astype(bool).to_numpy()
    evt_is_block = events["Event"].eq("BLOCK").to_numpy()
    attempt_home = np.where(evt_is_block, ~evt_is_home, evt_is_home)

    is_shot = events["Event"].isin(["SHOT","GOAL"]).to_numpy()
    is_fen  = events["Event"].isin(["SHOT","GOAL","MISS"]).to_numpy()

    home_label = strengths_df["team_str_home"]
    away_label = strengths_df["team_str_away"]

    # SF, SA, FF, FA, CF, CA
    counts = defaultdict(lambda: np.zeros(6, dtype=int))

    # --- Attribute each event to relevant combos on that second ---
    for e_idx, r in events.reset_index(drop=True).iterrows():
        s = int(r["sec"])
        att_home = bool(attempt_home[e_idx])

        label_for = home_label.iloc[s] if att_home else away_label.iloc[s]
        label_def = away_label.iloc[s] if att_home else home_label.iloc[s]

        w_shot = int(is_shot[e_idx])
        w_fen  = int(is_fen[e_idx])
        w_cor  = 1

        # FOR side
        if (att_home and side in {"home","both"}) or ((not att_home) and side in {"away","both"}):
            T_idx = H_team_idx if att_home else A_team_idx
            O_idx = A_opp_idx  if att_home else H_opp_idx

            team_on = T_idx[np.flatnonzero(M[T_idx, s])]
            if team_on.size >= n_team:
                team_combos = combinations(sorted(team_on.tolist()), n_team)
                if m_opp > 0:
                    opp_on = O_idx[np.flatnonzero(M[O_idx, s])]
                    opp_combos = list(combinations(sorted(opp_on.tolist()), m_opp)) if opp_on.size >= m_opp else []
                else:
                    opp_combos = [()]

                for tc in team_combos:
                    tc_keys = tuple(idx_all[i] for i in tc)
                    if m_opp == 0:
                        key = (label_for, tc_keys, ())
                        counts[key][0] += w_shot; counts[key][2] += w_fen; counts[key][4] += w_cor
                    else:
                        for oc in opp_combos:
                            oc_keys = tuple(idx_all[j] for j in oc)
                            key = (label_for, tc_keys, oc_keys)
                            counts[key][0] += w_shot; counts[key][2] += w_fen; counts[key][4] += w_cor

        # AGAINST side
        if (att_home and side in {"away","both"}) or ((not att_home) and side in {"home","both"}):
            T_idx = A_team_idx if att_home else H_team_idx
            O_idx = H_opp_idx  if att_home else A_opp_idx

            team_on = T_idx[np.flatnonzero(M[T_idx, s])]
            if team_on.size >= n_team:
                team_combos = combinations(sorted(team_on.tolist()), n_team)
                if m_opp > 0:
                    opp_on = O_idx[np.flatnonzero(M[O_idx, s])]
                    opp_combos = list(combinations(sorted(opp_on.tolist()), m_opp)) if opp_on.size >= m_opp else []
                else:
                    opp_combos = [()]

                for tc in team_combos:
                    tc_keys = tuple(idx_all[i] for i in tc)
                    if m_opp == 0:
                        key = (label_def, tc_keys, ())
                        counts[key][1] += w_shot; counts[key][3] += w_fen; counts[key][5] += w_cor
                    else:
                        for oc in opp_combos:
                            oc_keys = tuple(idx_all[j] for j in oc)
                            key = (label_def, tc_keys, oc_keys)
                            counts[key][1] += w_shot; counts[key][3] += w_fen; counts[key][5] += w_cor

    # --- Build DataFrame ---
    rows = []
    for (label, team_keys, opp_keys), vec in counts.items():
        row = {"Strength": label,
               "ShotsFor": vec[0], "ShotsAgainst": vec[1],
               "FenwickFor": vec[2], "FenwickAgainst": vec[3],
               "CorsiFor": vec[4], "CorsiAgainst": vec[5]}
        for i, mi in enumerate(team_keys, start=1):
            for n, v in zip(idx_names, mi, strict=False): row[f"p{i}_{n}"] = v
        for i, mi in enumerate(opp_keys, start=1):
            for n, v in zip(idx_names, mi, strict=False): row[f"opp{i}_{n}"] = v
        rows.append(row)

    if not rows:
        base_cols = []
        for k in range(1, n_team+1): base_cols += [f"p{k}_{n}" for n in idx_names]
        for k in range(1, m_opp+1):  base_cols += [f"opp{k}_{n}" for n in idx_names]
        base_cols += ["Strength","ShotsFor","ShotsAgainst","FenwickFor","FenwickAgainst","CorsiFor","CorsiAgainst"]
        if include_toi: base_cols += ["TOI"]
        # include differentials / shares / per60 columns as empty too
        base_cols += ["ShotsDifferential","FenwickDifferential","CorsiDifferential",
                      "ShotsFor%","FenwickFor%","CorsiFor%"]
        if include_toi:
            for col in ["ShotsFor","ShotsAgainst","ShotsDifferential",
                        "FenwickFor","FenwickAgainst","FenwickDifferential",
                        "CorsiFor","CorsiAgainst","CorsiDifferential"]:
                base_cols.append(f"{col}/60")
        return pd.DataFrame(columns=base_cols)

    df = pd.DataFrame(rows)

    # Ensure combo columns exist (some MI fields may be missing if constant)
    for k in range(1, n_team+1):
        for n in idx_names:
            col = f"p{k}_{n}"
            if col not in df.columns: df[col] = pd.NA
    for k in range(1, m_opp+1):
        for n in idx_names:
            col = f"opp{k}_{n}"
            if col not in df.columns: df[col] = pd.NA

    # ----- Optional TOI attach -----
    if include_toi:
        key_cols = []
        for k in range(1, n_team+1): key_cols += [f"p{k}_{n}" for n in idx_names]
        for k in range(1, m_opp+1):  key_cols += [f"opp{k}_{n}" for n in idx_names]
        key_cols += ["Strength"]

        if precomputed_toi is None:
            toi_df = combo_toi_by_strength(
                matrix_df, strengths_df,
                n_team=n_team, m_opp=m_opp,
                include_goalies_team=include_goalies_team,
                include_goalies_opp=include_goalies_opp,
                side=side,
                in_seconds=toi_in_seconds,
            )
        else:
            toi_df = precomputed_toi.copy()

        df = df.merge(toi_df[key_cols + ["TOI"]], on=key_cols, how="left")

    # Add +/- and shares
    df["ShotsDifferential"]   = df["ShotsFor"]   - df["ShotsAgainst"]
    df["FenwickDifferential"] = df["FenwickFor"] - df["FenwickAgainst"]
    df["CorsiDifferential"]   = df["CorsiFor"]   - df["CorsiAgainst"]

    denom = (df["ShotsFor"]   + df["ShotsAgainst"]).replace(0, np.nan)
    df["ShotsFor%"]   = df["ShotsFor"]   / denom
    denom = (df["FenwickFor"] + df["FenwickAgainst"]).replace(0, np.nan)
    df["FenwickFor%"] = df["FenwickFor"] / denom
    denom = (df["CorsiFor"]   + df["CorsiAgainst"]).replace(0, np.nan)
    df["CorsiFor%"]   = df["CorsiFor"]   / denom

    # Per-60 (if TOI attached)
    ordered = []
    for k in range(1, n_team+1): ordered += [f"p{k}_{n}" for n in idx_names]
    for k in range(1, m_opp+1):  ordered += [f"opp{k}_{n}" for n in idx_names]
    ordered += ["Strength",
                "ShotsFor","ShotsAgainst","ShotsDifferential","ShotsFor%",
                "FenwickFor","FenwickAgainst","FenwickDifferential","FenwickFor%",
                "CorsiFor","CorsiAgainst","CorsiDifferential","CorsiFor%"]
    if include_toi:
        ordered += ["TOI"]
        # convert TOI to minutes for per-60 math if needed
        toi_minutes = df["TOI"] if not toi_in_seconds else (df["TOI"] / 60.0)
        toi_minutes = toi_minutes.replace(0, np.nan)
        for col in ["ShotsFor","ShotsAgainst","ShotsDifferential",
                    "FenwickFor","FenwickAgainst","FenwickDifferential",
                    "CorsiFor","CorsiAgainst","CorsiDifferential"]:
            df[f"{col}/60"] = df[col] * 60.0 / toi_minutes
        ordered += [f"{c}/60" for c in ["ShotsFor","ShotsAgainst","ShotsDifferential",
                                        "FenwickFor","FenwickAgainst","FenwickDifferential",
                                        "CorsiFor","CorsiAgainst","CorsiDifferential"]]


    # Guarantee all columns exist (edge cases)
    for col in ordered:
        if col not in df.columns: df[col] = pd.NA



    return df[ordered].sort_values(["Strength","CorsiFor","CorsiAgainst"], ascending=[True, False, False]).reset_index(drop=True)


def engineer_xg_features(
    pbp_df: pd.DataFrame,
    *,
    goal_x: float = 89.0,
    goal_y: float = 0.0,
    rebound_window_s: int = 3,
    on_off_events: tuple = ("ON", "OFF"),
    shot_like_events_prev: tuple = ("SHOT",),   # previous-event types that can parent a rebound
) -> pd.DataFrame:
    """
    .. deprecated::
        xG functionality has been sunset. This function will be removed in a future release.

    Add all xG feature columns to a copy of pbp_df and return it.

    Creates/updates:
      x_norm, y_norm, distanceFromGoal, angle_signed,
      isHome, strengthDiff, scoreDiff,
      previousEvent, previousTeam, previousElapsedTime, timeDiff, isRebound,
      shooterSkaters, defendingSkaters, shootEmptyNet,
      isGoal

    Assumes columns like: gameId, elapsedTime, Event, eventTeam, homeTeam, awayTeam,
    xCoord, yCoord, homeScore, awayScore, home_on_count, away_on_count,
    pulled_home, pulled_away.
    Missing ones are created as NA and handled gracefully.
    """
    import warnings
    warnings.warn(
        "engineer_xg_features is deprecated and will be removed in a future release. "
        "xG functionality has been sunset.",
        DeprecationWarning,
        stacklevel=2,
    )
    df = _ensure_legacy_event_columns(pbp_df)

    # --- Normalise unified-schema column aliases to legacy names ---
    # Unified schema uses snake_case; legacy code uses camelCase.
    col_aliases = {
        "game_id": "gameId",
        "event": "Event",
        "game_seconds": "elapsedTime",
        "x_coord": "xCoord",
        "y_coord": "yCoord",
        "score_home": "homeScore",
        "score_away": "awayScore",
    }
    for unified, legacy in col_aliases.items():
        if unified in df.columns and legacy not in df.columns:
            df[legacy] = df[unified]
    if "Event" in df.columns:
        event = df["Event"].astype("string").str.lower()
        df["Event"] = event.map(_EVENTTYPE_TO_LEGACY_EVENT).fillna(event.str.upper())

    # --- Ensure required columns exist to avoid KeyErrors ---
    need_cols = [
        "gameId", "elapsedTime", "Event", "eventTeam", "homeTeam", "awayTeam",
        "xCoord", "yCoord", "homeScore", "awayScore",
        "home_on_count", "away_on_count", "pulled_home", "pulled_away"
    ]
    for c in need_cols:
        if c not in df.columns:
            df[c] = pd.NA

    # ============================================
    # Geometry: normalize coords to attack +x, preserve handedness
    # ============================================
    x_raw = pd.to_numeric(df["xCoord"], errors="coerce").to_numpy(dtype="float64")
    y_raw = pd.to_numeric(df["yCoord"], errors="coerce").to_numpy(dtype="float64")

    sign = np.where(np.isfinite(x_raw) & (x_raw < 0), -1.0, 1.0)  # mirror to +x; NaNs -> +1
    x_norm = sign * x_raw
    y_norm = sign * y_raw

    df["x_norm"] = x_norm
    df["y_norm"] = y_norm

    dx = goal_x - x_norm
    dy = goal_y - y_norm
    df["distanceFromGoal"] = np.hypot(dx, dy)
    df["angle_signed"] = np.degrees(np.arctan2(y_norm, dx))  # ~[-90, 90]
    if "shot_distance_ft" in df.columns:
        df["distanceFromGoal"] = df["distanceFromGoal"].fillna(
            pd.to_numeric(df["shot_distance_ft"], errors="coerce")
        )
    if "shot_angle_deg" in df.columns:
        df["angle_signed"] = df["angle_signed"].fillna(
            pd.to_numeric(df["shot_angle_deg"], errors="coerce")
        )

    # ============================================
    # Home/away role for this event
    # ============================================
    event_team = df["eventTeam"].astype("string").fillna("__missing__")
    home_team = df["homeTeam"].astype("string").fillna("__missing__")
    away_team = df["awayTeam"].astype("string").fillna("__missing__")
    df["isHome"] = event_team.eq(home_team).astype("boolean")

    # ============================================
    # Strength diff from shooter's perspective (skaters on ice)
    # ============================================
    home_on = pd.to_numeric(df["home_on_count"], errors="coerce")
    away_on = pd.to_numeric(df["away_on_count"], errors="coerce")

    df["strengthDiff"] = np.where(
        event_team.eq(home_team),
        (home_on - away_on).to_numpy(dtype="float64"),
        np.where(
            event_team.eq(away_team),
            (away_on - home_on).to_numpy(dtype="float64"),
            np.nan
        )
    )

    # ============================================
    # ScoreDiff from shooter's perspective (pre-shot; undo goal on this row)
    # ============================================
    home_sc = pd.to_numeric(df["homeScore"], errors="coerce")
    away_sc = pd.to_numeric(df["awayScore"], errors="coerce")

    is_goal = df["Event"].eq("GOAL")
    is_home_team = event_team.eq(home_team)
    is_away_team = event_team.eq(away_team)

    # undo the increment on GOAL rows so score diff is the state *before* the shot
    home_sc_pre = np.where(is_goal & is_home_team, home_sc - 1, home_sc)
    away_sc_pre = np.where(is_goal & is_away_team, away_sc - 1, away_sc)

    df["scoreDiff"] = np.where(
        is_home_team,
        home_sc_pre - away_sc_pre,
        np.where(is_away_team, away_sc_pre - home_sc_pre, np.nan)
    ).astype("float64")

    # ============================================
    # Shooter/defender skater counts
    # ============================================
    df["shooterSkaters"] = np.where(is_home_team, home_on, np.where(is_away_team, away_on, np.nan))
    df["defendingSkaters"] = np.where(is_home_team, away_on, np.where(is_away_team, home_on, np.nan))

    # ============================================
    # Empty-net (the net being attacked has no goalie)
    # Using pulled_* flags from feed
    # ============================================
    pulled_home = (pd.to_numeric(df["pulled_home"], errors="coerce") == 1)
    pulled_away = (pd.to_numeric(df["pulled_away"], errors="coerce") == 1)

    df["shootEmptyNet"] = (
        (is_home_team & pulled_away) | (is_away_team & pulled_home)
    ).astype("boolean")

    # ============================================
    # Rebounds: previous shot-like by same team within window
    # ============================================
    df["elapsedTime"] = pd.to_numeric(df["elapsedTime"], errors="coerce")
    df = df.sort_values(["gameId", "elapsedTime"], kind="mergesort")

    is_play = ~df["Event"].isin(on_off_events)
    is_shot_like = df["Event"].isin(shot_like_events_prev)

    df.loc[is_play, "previousEvent"] = df.loc[is_play].groupby("gameId")["Event"].shift(1)
    df.loc[is_play, "previousTeam"] = df.loc[is_play].groupby("gameId")["eventTeam"].shift(1)
    df.loc[is_play, "previousEventSameTeam"] = df.loc[is_play]['previousTeam'] == df.loc[is_play]['eventTeam']
    df.loc[is_play, "previousElapsedTime"] = df.loc[is_play].groupby("gameId")["elapsedTime"].shift(1)
    df.loc[is_play, "previousEventDistanceFromGoal"] = df.loc[is_play].groupby("gameId")["distanceFromGoal"].shift(1)
    df.loc[is_play, "previousEventAngleSigned"] = df.loc[is_play].groupby("gameId")["angle_signed"].shift(1)
    df.loc[is_play, "previousEventXNorm"] = df.loc[is_play].groupby("gameId")["x_norm"].shift(1)
    df.loc[is_play, "previousEventYNorm"] = df.loc[is_play].groupby("gameId")["y_norm"].shift(1)


    df["timeDiff"] = df["elapsedTime"] - df["previousElapsedTime"]
    previous_team = df["previousTeam"].astype("string").fillna("__missing__")

    mask_rebound = (
        df["previousEvent"].isin(shot_like_events_prev)
        & is_shot_like
        & previous_team.eq(event_team)
        & df["timeDiff"].between(0, rebound_window_s, inclusive="both")
    )

    df["isRebound"] = pd.Series(mask_rebound, index=df.index).where(is_play, pd.NA).astype("boolean")

    # ============================================
    # Goal flag
    # ============================================
    df["isGoal"] = df["Event"].eq("GOAL").astype("boolean")

    # Stamp the feature schema version for ML reproducibility
    df["feature_version"] = "xg_v1"

    return df

def _ensure_columns(df, cols, fill_val=np.nan):
    """Create any missing columns so the pipeline won't crash."""
    missing = [c for c in cols if c not in df.columns]
    if missing:
        df = df.copy()
        for c in missing:
            df[c] = fill_val
    return df

def build_shots_design_matrix(pbp_df: pd.DataFrame) -> pd.DataFrame:
    """
    Slice shots, coerce dtypes, and one-hot encode categoricals.
    Returns a design matrix with columns ready to align to training features.
    """
    # Ensure required columns exist (no-ops if already there)
    pbp_df = _ensure_columns(pbp_df, BASE_NUM + BASE_BOOL + CAT_COLS + ["Event"])

    # Filter to shot-like events used in training
    shots = pbp_df.loc[pbp_df["Event"].isin(EVENTS_FOR_XG)].copy()

    # Dtype coercion (safe)
    for c in BASE_NUM:
        shots[c] = pd.to_numeric(shots[c], errors="coerce")
    for c in BASE_BOOL:
        shots[c] = shots[c].fillna(False).astype("int8")  # model expects numeric
    for c in CAT_COLS:
        shots[c] = shots[c].astype("string").str.strip().fillna("<NA>")

    # One-hot encode categoricals
    X = pd.get_dummies(
        shots[BASE_NUM + BASE_BOOL + CAT_COLS],
        columns=CAT_COLS,
        dummy_na=True,   # keep NA bucket consistent with training
        drop_first=False
    )
    return shots, X

def predict_xg_for_pbp(pbp_df: pd.DataFrame,
                       model_path: str = MODEL_PATH,
                       feat_path: str = FEAT_PATH,
                       xg_colname: str = "xG") -> pd.DataFrame:
    """
    .. deprecated::
        xG functionality has been sunset. This function will be removed in a future release.

    Returns a copy of pbp_df with an 'xG' column filled only for shot rows.
    """
    import warnings
    warnings.warn(
        "predict_xg_for_pbp is deprecated and will be removed in a future release. "
        "xG functionality has been sunset.",
        DeprecationWarning,
        stacklevel=2,
    )
    import joblib  # noqa: F401 (used inside _align_to_training_columns)
    import xgboost as xgb

    # Build design matrix from PBP
    shots, X = build_shots_design_matrix(pbp_df)
    if shots.empty:
        out = pbp_df.copy()
        out[xg_colname] = np.nan
        return out

    # Load model + training feature order
    booster = xgb.Booster()
    booster.load_model(model_path)
    joblib.load(feat_path)  # list of column names used during training (after one-hot)

    # Align columns to training (create missing, keep order)
    X_aligned = _align_to_training_columns(X, feat_path)

    # Predict
    dmat = xgb.DMatrix(X_aligned.to_numpy(dtype=np.float32))
    shots[xg_colname] = booster.predict(dmat)

    # Merge xG back to PBP on index (shots keeps original index)
    out = pbp_df.copy()
    out[xg_colname] = np.nan
    out.loc[shots.index, xg_colname] = shots[xg_colname].values
    return out

def _align_to_training_columns(X: pd.DataFrame, feat_path: str) -> pd.DataFrame:
    """Safely align feature matrix X to the training column list stored at feat_path."""
    import joblib
    train_cols = joblib.load(feat_path)  # list of column names used during training (after one-hot)

    # Ensure train_cols are unique (defensive)
    if len(train_cols) != len(pd.Index(train_cols).unique()):
        # Keep first occurrence to preserve model column order
        train_cols = list(pd.Index(train_cols).unique())

    # Make sure all column labels are strings (avoids 1 vs "1" collisions later)
    X = X.copy()
    X.columns = X.columns.astype(str)

    # === 1) DEDUPE ===
    if not X.columns.is_unique:
        # For one-hot/dummy duplicates, max() is correct (any 1 wins).
        # For numeric engineered duplicates, consider swapping to .mean() if that’s more appropriate.
        X = X.T.groupby(level=0).max().T

    # === 2) FILL MISSING ===
    missing = [c for c in train_cols if c not in X.columns]
    if missing:
        # Add as float to match model’s expected dtype
        for c in missing:
            X[c] = 0.0

    # === 3) DROP EXTRAS ===
    extras = [c for c in X.columns if c not in train_cols]
    if extras:
        X = X.drop(columns=extras)

    # === 4) ORDER ===
    X = X[train_cols]

    # Final sanity checks
    assert X.columns.is_unique, "Post-alignment columns are still non-unique."
    assert list(X.columns) == list(train_cols), "Column order/contents don’t match training features."
    return X

def pipeline(game_id):
    """
    .. deprecated::
        xG functionality has been sunset. This function will be removed in a future release.

    Full pipeline: scrape game PBP, engineer xG features, predict xG,
    build on-ice wide dataset, and scrape shifts + player info.
    Returns (pbp_with_xg_wide, players_df).
    """
    import warnings
    warnings.warn(
        "pipeline is deprecated and will be removed in a future release. "
        "xG functionality has been sunset.",
        DeprecationWarning,
        stacklevel=2,
    )

    # game_id = 2025020110

    from .compat import build_on_ice_wide, scrape_game, scrape_shifts

    cols = ["player_name", "jersey_number", "team_type", "team_name", "isHome", "teamId", "playerId", "sweaterNumber", "positionCode",
        "headshot", "firstName.default", "lastName.default", "fullName", "gameId", "homeTeam", "awayTeam"]
    shifts_df = scrape_shifts(game_id)
    players_df = shifts_df[cols].drop_duplicates().reset_index(drop=True)
    players_df["team"] = np.where(players_df["isHome"], players_df["homeTeam"], players_df["awayTeam"])
    players_df["position"] = np.where(~players_df["positionCode"].isin(["G", "D"]), "F", players_df["positionCode"])

    game = scrape_game(game_id)
    pbp_df = engineer_xg_features(game)
    pbp_with_xg = predict_xg_for_pbp(pbp_df)
    pbp_with_xg_wide = build_on_ice_wide(pbp_with_xg, max_skaters=6, include_goalie=True, drop_list_cols=False)
    # pbp_with_xg_wide.sample(10)
    return pbp_with_xg_wide, players_df

def toi_by_strength(pbp_change_events: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate total time on ice per game-strength state (e.g., 5v5, 6*v5, 4v6*).

    Parameters
    ----------
    pbp_change_events : pd.DataFrame
        Must contain:
        ['Event', 'Per', 'elapsedTime', 'eventTeam', 'player1Id', 'isGoalie']
        with 'Event' in ['ON', 'OFF'].

    Returns
    -------
    pd.DataFrame
        Columns: ['strength', 'seconds', 'minutes']
    """

    pbp_change_events = _ensure_legacy_event_columns(pbp_change_events)
    df = (pbp_change_events
          .loc[pbp_change_events['Event'].isin(['ON', 'OFF']),
               ['Event', 'Per', 'elapsedTime', 'eventTeam', 'player1Id', 'isGoalie']]
          .copy())

    # Process OFFs before ONs if simultaneous
    df['event_order'] = np.where(df['Event'].eq('OFF'), 0, 1)
    df = df.sort_values(['elapsedTime', 'event_order'], kind='mergesort').drop(columns='event_order')

    # Identify the two teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected exactly 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)

    # Track on-ice skaters and goalies
    skaters_present = {t1: set(), t2: set()}
    goalies_present = {t1: set(), t2: set()}

    def strength_label():
        s1 = len(skaters_present[t1])
        s2 = len(skaters_present[t2])
        g1 = len(goalies_present[t1]) > 0
        g2 = len(goalies_present[t2]) > 0
        left  = f"{s1}{'' if g1 else '*'}"
        right = f"{s2}{'' if g2 else '*'}"
        return f"{left}v{right}"

    segments = []
    prev_t = 0

    for ts, grp in df.groupby('elapsedTime', sort=True):
        # Accumulate segment for current state
        if ts > prev_t:
            segments.append({
                'start': prev_t,
                'end': ts,
                'seconds': ts - prev_t,
                'strength': strength_label()
            })

        # Apply changes at this timestamp
        off = grp.loc[grp['Event'].eq('OFF')]
        on  = grp.loc[grp['Event'].eq('ON')]

        for _, r in off.iterrows():
            team, pid = r['eventTeam'], int(r['player1Id'])
            if int(r['isGoalie']) == 1:
                goalies_present[team].discard(pid)
            else:
                skaters_present[team].discard(pid)

        for _, r in on.iterrows():
            team, pid = r['eventTeam'], int(r['player1Id'])
            if int(r['isGoalie']) == 1:
                goalies_present[team].add(pid)
            else:
                skaters_present[team].add(pid)

        prev_t = ts

    # Use final event time as end of game
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        segments.append({
            'start': prev_t,
            'end': game_end,
            'seconds': game_end - prev_t,
            'strength': strength_label()
        })

    seg_df = pd.DataFrame(segments)
    if seg_df.empty:
        return pd.DataFrame(columns=['strength', 'seconds', 'minutes'])

    out = (seg_df.groupby('strength', as_index=False)['seconds']
                 .sum()
                 .sort_values('seconds', ascending=False))
    out['minutes'] = out['seconds'] / 60
    return out

def toi_by_player_and_strength(pbp_change_events: pd.DataFrame) -> pd.DataFrame:
    """
    Compute time on ice per player per game-strength (e.g., 5v5, 6*v5).

    Parameters
    ----------
    pbp_change_events : DataFrame
        Must have ['Event','Per','elapsedTime','eventTeam','player1Id','player1Name','isGoalie'].
        Only ON/OFF events should be included.

    Returns
    -------
    DataFrame with columns:
        ['player1Id','player1Name','eventTeam','strength','seconds','minutes']
    """

    pbp_change_events = _ensure_legacy_event_columns(pbp_change_events)
    df = (pbp_change_events
          .loc[pbp_change_events['Event'].isin(['ON', 'OFF']),
               ['Event','Per','elapsedTime','eventTeam','player1Id','player1Name','isGoalie']]
          .copy())

    # Ensure proper event order: OFF before ON at same timestamp
    df['event_order'] = np.where(df['Event'].eq('OFF'), 0, 1)
    df = df.sort_values(['elapsedTime','event_order'], kind='mergesort').drop(columns='event_order')

    # Identify teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, got {len(teams)}: {teams}")
    t1, t2 = sorted(teams)

    # Track current on-ice skaters/goalies per team
    on_ice = {t1: set(), t2: set()}
    goalies = {t1: set(), t2: set()}

    # Time accumulator
    toi = defaultdict(lambda: defaultdict(float))  # toi[player_id][strength] = seconds
    player_info = {}  # player_id -> (name, team)

    def strength_label():
        s1 = len(on_ice[t1])
        s2 = len(on_ice[t2])
        g1 = len(goalies[t1]) > 0
        g2 = len(goalies[t2]) > 0
        left  = f"{s1}{'' if g1 else '*'}"
        right = f"{s2}{'' if g2 else '*'}"
        return f"{left}v{right}"

    prev_t = 0

    for ts, grp in df.groupby('elapsedTime', sort=True):
        # Record time for current strength
        if ts > prev_t:
            dt = ts - prev_t
            str_label = strength_label()
            for team in [t1, t2]:
                for pid in list(on_ice[team]) + list(goalies[team]):
                    toi[pid][str_label] += dt
        # Apply OFF events
        off = grp.loc[grp['Event'].eq('OFF')]
        for _, r in off.iterrows():
            team, pid = r['eventTeam'], int(r['player1Id'])
            player_info[pid] = (r['player1Name'], team)
            if int(r['isGoalie']) == 1:
                goalies[team].discard(pid)
            else:
                on_ice[team].discard(pid)
        # Apply ON events
        on = grp.loc[grp['Event'].eq('ON')]
        for _, r in on.iterrows():
            team, pid = r['eventTeam'], int(r['player1Id'])
            player_info[pid] = (r['player1Name'], team)
            if int(r['isGoalie']) == 1:
                goalies[team].add(pid)
            else:
                on_ice[team].add(pid)

        prev_t = ts

    # Add final segment up to end of game
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        dt = game_end - prev_t
        str_label = strength_label()
        for team in [t1, t2]:
            for pid in list(on_ice[team]) + list(goalies[team]):
                toi[pid][str_label] += dt

    # Convert to DataFrame
    records = []
    for pid, strengths in toi.items():
        name, team = player_info[pid]
        for strength, seconds in strengths.items():
            records.append({
                'player1Id': pid,
                'player1Name': name,
                'eventTeam': team,
                'strength': strength,
                'seconds': seconds,
                'minutes': seconds / 60
            })

    out = pd.DataFrame(records)
    return (out.sort_values(['eventTeam','player1Name','strength'])
               .reset_index(drop=True))


def toi_by_player_and_score_state(pbp_change_events: pd.DataFrame) -> pd.DataFrame:
    """
    Compute player TOI split by score differential and score state.

    Score differential is reported from the player's team perspective:
      - positive => leading
      - zero     => tied
      - negative => trailing

    Parameters
    ----------
    pbp_change_events : DataFrame
        Must contain ON/OFF rows with:
        ['Event', 'elapsedTime', 'eventTeam', 'player1Id', 'player1Name', 'isGoalie']
        and score/team context columns:
        ['homeScore', 'awayScore', 'homeTeam', 'awayTeam']

    Returns
    -------
    DataFrame with columns:
        ['player1Id', 'player1Name', 'eventTeam', 'score_diff', 'score_state', 'seconds', 'minutes']
    """
    pbp_change_events = _ensure_legacy_event_columns(pbp_change_events)
    required = {
        "Event", "elapsedTime", "eventTeam", "player1Id", "player1Name", "isGoalie",
        "homeScore", "awayScore", "homeTeam", "awayTeam",
    }
    missing = required.difference(pbp_change_events.columns)
    if missing:
        raise ValueError(f"pbp_change_events is missing required columns: {sorted(missing)}")

    df = (
        pbp_change_events.loc[
            pbp_change_events["Event"].isin(["ON", "OFF"]),
            [
                "Event", "elapsedTime", "eventTeam", "player1Id", "player1Name",
                "isGoalie", "homeScore", "awayScore", "homeTeam", "awayTeam",
            ],
        ]
        .copy()
    )

    if df.empty:
        return pd.DataFrame(
            columns=[
                "player1Id", "player1Name", "eventTeam", "score_diff",
                "score_state", "seconds", "minutes",
            ]
        )

    df["event_order"] = np.where(df["Event"].eq("OFF"), 0, 1)
    df = df.sort_values(["elapsedTime", "event_order"], kind="mergesort").drop(columns="event_order")

    teams = df["eventTeam"].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, got {len(teams)}: {teams}")
    t1, t2 = sorted(teams)

    score_timeline = (
        pbp_change_events.loc[:, ["elapsedTime", "homeScore", "awayScore", "homeTeam", "awayTeam"]]
        .copy()
        .sort_values("elapsedTime", kind="mergesort")
    )
    score_timeline["homeScore"] = pd.to_numeric(score_timeline["homeScore"], errors="coerce")
    score_timeline["awayScore"] = pd.to_numeric(score_timeline["awayScore"], errors="coerce")
    score_timeline["homeTeam"] = score_timeline["homeTeam"].ffill().bfill()
    score_timeline["awayTeam"] = score_timeline["awayTeam"].ffill().bfill()
    score_timeline["homeScore"] = score_timeline["homeScore"].ffill().fillna(0)
    score_timeline["awayScore"] = score_timeline["awayScore"].ffill().fillna(0)
    score_by_time = (
        score_timeline.groupby("elapsedTime", as_index=True)
        .agg(
            homeScore=("homeScore", "last"),
            awayScore=("awayScore", "last"),
            homeTeam=("homeTeam", "last"),
            awayTeam=("awayTeam", "last"),
        )
    )

    home_team = score_timeline["homeTeam"].dropna().iloc[0] if score_timeline["homeTeam"].notna().any() else t1
    away_team = score_timeline["awayTeam"].dropna().iloc[0] if score_timeline["awayTeam"].notna().any() else t2

    on_ice = {t1: set(), t2: set()}
    goalies = {t1: set(), t2: set()}
    toi = defaultdict(lambda: defaultdict(float))
    player_info: dict[int, tuple[str, str]] = {}

    current_home_score = 0.0
    current_away_score = 0.0

    def score_diff_for_team(team: str) -> int:
        if team == home_team:
            return int(current_home_score - current_away_score)
        if team == away_team:
            return int(current_away_score - current_home_score)
        raise ValueError(f"Unexpected team '{team}' for home/away mapping")

    def score_state_from_diff(score_diff: int) -> str:
        if score_diff > 0:
            return "leading"
        if score_diff < 0:
            return "trailing"
        return "tied"

    grouped_changes = {int(ts): grp for ts, grp in df.groupby("elapsedTime", sort=True)}
    timeline_seconds = sorted(set(grouped_changes).union(int(ts) for ts in score_by_time.index.tolist()))

    prev_t = 0
    for ts_int in timeline_seconds:
        if ts_int > prev_t:
            dt = ts_int - prev_t
            for team in (t1, t2):
                diff = score_diff_for_team(team)
                for pid in list(on_ice[team]) + list(goalies[team]):
                    toi[pid][diff] += dt

        if ts_int in score_by_time.index:
            current_home_score = float(score_by_time.loc[ts_int, "homeScore"])
            current_away_score = float(score_by_time.loc[ts_int, "awayScore"])

        grp = grouped_changes.get(ts_int)
        if grp is not None:
            off = grp.loc[grp["Event"].eq("OFF")]
            for _, r in off.iterrows():
                team, pid = r["eventTeam"], int(r["player1Id"])
                player_info[pid] = (r["player1Name"], team)
                if int(r["isGoalie"]) == 1:
                    goalies[team].discard(pid)
                else:
                    on_ice[team].discard(pid)

            on = grp.loc[grp["Event"].eq("ON")]
            for _, r in on.iterrows():
                team, pid = r["eventTeam"], int(r["player1Id"])
                player_info[pid] = (r["player1Name"], team)
                if int(r["isGoalie"]) == 1:
                    goalies[team].add(pid)
                else:
                    on_ice[team].add(pid)

        prev_t = ts_int

    game_end = int(pd.to_numeric(df["elapsedTime"], errors="coerce").max())
    if game_end > prev_t:
        dt = game_end - prev_t
        for team in (t1, t2):
            diff = score_diff_for_team(team)
            for pid in list(on_ice[team]) + list(goalies[team]):
                toi[pid][diff] += dt

    records = []
    for pid, splits in toi.items():
        name, team = player_info[pid]
        for diff, seconds in splits.items():
            records.append(
                {
                    "player1Id": pid,
                    "player1Name": name,
                    "eventTeam": team,
                    "score_diff": diff,
                    "score_state": score_state_from_diff(int(diff)),
                    "seconds": seconds,
                    "minutes": seconds / 60,
                }
            )

    out = pd.DataFrame(records)
    if out.empty:
        return pd.DataFrame(
            columns=[
                "player1Id", "player1Name", "eventTeam", "score_diff",
                "score_state", "seconds", "minutes",
            ]
        )
    return out.sort_values(
        ["eventTeam", "player1Name", "score_diff"]
    ).reset_index(drop=True)

def on_ice_stats_by_player_strength(
    pbp: pd.DataFrame,
    *,
    xg_col_candidates=("xG","xg","shot_xg","xg_shot"),
    include_goalies: bool = False,
    rates: bool = False,          # if True, add per60 rates for key metrics
    rate_fields=("CF","CA","FF","FA","SF","SA","xGF","xGA","GF","GA","PF","PA")
) -> pd.DataFrame:
    """
    Compute per-player, per-strength on-ice stats + TOI (and optional per60 rates).

    Required columns in `pbp` (ON/OFF, plus play rows like SHOT/GOAL/BLOCK/MISS/PENL/GIVE/TAKE):
        'Event', 'elapsedTime', 'eventTeam'
    For ON/OFF rows also provide:
        'player1Id', 'player1Name', 'isGoalie' (isGoalie in {0,1})

    Event semantics assumed (typical NHL feeds):
        - GOAL/SHOT/MISS: eventTeam is *shooting* team.
        - BLOCK: eventTeam is the *blocking* (defending) team.
                 The attempt counts for the opponent (shooting) team.
        - PENL: eventTeam is the *penalized* team.
                On-ice players of the *other* team get PF; penalized team gets PA.
        - GIVE/TAKE (or GIVEAWAY/TAKEAWAY): carried as *_for for eventTeam, *_against for opponent.

    Naming:
        CF/CA  = Corsi (all attempts incl. blocks)
        FF/FA  = Fenwick (attempts excl. blocks)
        SF/SA  = Shots on goal (SHOT + GOAL)
        xGF/xGA = expected goals for/against
        GF/GA  = goals
        PF/PA  = penalties drawn/taken while on-ice

    Parameters
    ----------
    include_goalies : include goalies in attributions (strength counts still exclude them).
    rates           : if True, appends <field>_per60 for fields in `rate_fields`.

    Returns
    -------
    One row per player per strength with TOI + on-ice stats (and optional per60 rates).
    """

    # ---- Prep & ordering ----
    pbp = _ensure_legacy_event_columns(pbp)
    need_cols = ['Event','elapsedTime','eventTeam']
    for c in need_cols:
        if c not in pbp.columns:
            raise ValueError(f"pbp must contain column '{c}'")

    xg_col = next((c for c in xg_col_candidates if c in pbp.columns), None)

    df = pbp.copy()
    # gameplay rows first at a timestamp, then OFF, then ON
    df['_chg'] = np.where(df['Event'].isin(['OFF','ON']), 1, 0)
    df['_off_on'] = np.where(df['Event'].eq('OFF'), 0, np.where(df['Event'].eq('ON'), 1, 2))
    df = df.sort_values(['elapsedTime','_chg','_off_on'], kind='mergesort')

    # Identify teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)
    other = {t1: t2, t2: t1}

    # On-ice tracking
    skaters_on = {t1: set(), t2: set()}
    goalies_on = {t1: set(), t2: set()}
    player_info = {}  # pid -> (name, team)

    # Accumulators
    toi = defaultdict(float)  # (pid,strength) -> seconds
    stats = defaultdict(lambda: defaultdict(float))  # (pid,strength) -> metric -> value

    def strength_label():
        s1, s2 = len(skaters_on[t1]), len(skaters_on[t2])
        g1, g2 = len(goalies_on[t1]) > 0, len(goalies_on[t2]) > 0
        left  = f"{s1}{'' if g1 else '*'}"
        right = f"{s2}{'' if g2 else '*'}"
        return f"{left}v{right}"

    def iter_players(team):
        return (list(skaters_on[team]) + list(goalies_on[team])) if include_goalies else list(skaters_on[team])

    # Attribute a *play* row at current strength
    def attribute_play(row, s):
        evt = str(row['Event'])
        team = row.get('eventTeam')
        if team not in (t1, t2):  # ignore rows without a valid team
            return

        # SHOT/GOAL/MISS/ BLOCK  -> CF/CA, FF/FA, SF/SA, GF/GA, xGF/xGA
        if evt in ('GOAL','SHOT','MISS','BLOCK'):
            if evt == 'BLOCK':
                off_team, def_team = other[team], team
                is_block, is_shot, is_goal, _is_miss = True, False, False, False
                xg = 0.0
            else:
                off_team, def_team = team, other[team]
                is_goal = (evt == 'GOAL')
                is_shot = (evt == 'SHOT') or is_goal
                is_block = False
                xg = float(row[xg_col]) if xg_col and pd.notna(row.get(xg_col)) else 0.0

            # FOR (offense)
            for pid in iter_players(off_team):
                # Corsi/Fenwick/Shots/Goals
                stats[(pid,s)]['CF'] += 1
                if not is_block: stats[(pid,s)]['FF'] += 1
                if is_shot:      stats[(pid,s)]['SF'] += 1
                if is_goal:      stats[(pid,s)]['GF'] += 1
                # xG
                stats[(pid,s)]['xGF'] += xg

            # AGAINST (defense)
            for pid in iter_players(def_team):
                stats[(pid,s)]['CA'] += 1
                if not is_block: stats[(pid,s)]['FA'] += 1
                if is_shot:      stats[(pid,s)]['SA'] += 1
                if is_goal:      stats[(pid,s)]['GA'] += 1
                stats[(pid,s)]['xGA'] += xg
            return

        # PENALTIES  -> PF/PA (penalized team is eventTeam)
        if evt in ('PENL','PEN','PENALTY'):
            penalized = team
            benefited = other[team]
            for pid in iter_players(benefited):
                stats[(pid,s)]['PF'] += 1
            for pid in iter_players(penalized):
                stats[(pid,s)]['PA'] += 1
            return

        # Giveaways / Takeaways if you still want them in this table (optional)
        if evt in ('GIVE','GIVEAWAY'):
            gw, op = team, other[team]
            for pid in iter_players(gw): stats[(pid,s)]['GIVE_for'] += 1
            for pid in iter_players(op): stats[(pid,s)]['GIVE_against'] += 1
            return
        if evt in ('TAKE','TAKEAWAY'):
            tk, op = team, other[team]
            for pid in iter_players(tk): stats[(pid,s)]['TAKE_for'] += 1
            for pid in iter_players(op): stats[(pid,s)]['TAKE_against'] += 1
            return

    # ---- Main timeline sweep ----
    times = df['elapsedTime'].dropna().astype(int).unique()
    prev_t = 0

    for ts in times:
        # 1) Attribute gameplay at this time using current on-ice
        plays = df[(df['elapsedTime']==ts) & (~df['Event'].isin(['ON','OFF']))]
        if not plays.empty:
            s = strength_label()
            for _, r in plays.iterrows():
                attribute_play(r, s)

        # 2) TOI from prev_t -> ts
        if ts > prev_t:
            dt = ts - prev_t
            s = strength_label()
            for tm in (t1, t2):
                for pid in iter_players(tm):
                    toi[(pid,s)] += dt
            prev_t = ts

        # 3) Apply roster changes (OFF then ON; already ordered)
        chg = df[(df['elapsedTime']==ts) & (df['Event'].isin(['ON','OFF']))]
        for _, r in chg.iterrows():
            evt = r['Event']; team = r.get('eventTeam'); pid = r.get('player1Id')
            if pd.isna(team) or pd.isna(pid):
                continue
            pid = int(pid)
            player_info[pid] = (r.get('player1Name', str(pid)), team)
            is_g = int(r.get('isGoalie', 0)) == 1
            if evt == 'OFF':
                (goalies_on if is_g else skaters_on)[team].discard(pid)
            else:
                (goalies_on if is_g else skaters_on)[team].add(pid)

    # Close final segment
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        dt = game_end - prev_t
        s = strength_label()
        for tm in (t1, t2):
            for pid in iter_players(tm):
                toi[(pid,s)] += dt

    # ---- Build output ----
    rows = []
    for (pid, s), sec in toi.items():
        name, team = player_info.get(pid, (str(pid), None))
        base = {
            'player1Id': pid,
            'player1Name': name,
            'eventTeam': team,
            'strength': s,
            'seconds': sec,
            'minutes': sec/60.0,
            # standard metrics initialized to 0
            'CF':0,'CA':0,'FF':0,'FA':0,'SF':0,'SA':0,'GF':0,'GA':0,'xGF':0.0,'xGA':0.0,
            'PF':0,'PA':0
        }
        base.update(stats[(pid,s)])  # merges any counted fields
        rows.append(base)

    out = pd.DataFrame(rows)
    if out.empty:
        return out

    # Optional per60 rates
    if rates:
        # avoid division by zero: only compute for positive TOI
        per60 = (out['seconds'].replace(0, np.nan) / 3600.0)
        for f in rate_fields:
            if f in out.columns:
                out[f + '_per60'] = out[f] / per60
        out = out.fillna({c:0 for c in out.columns if c.endswith('_per60')})

    # Pretty order
    order_cols = ['player1Id','player1Name','eventTeam','strength','seconds','minutes',
                  'CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA']
    rate_cols = [c for c in out.columns if c.endswith('_per60')]
    out = out.reindex(columns=order_cols + rate_cols).sort_values(
        ['eventTeam','player1Name','strength']
    ).reset_index(drop=True)

    return out

def combo_on_ice_stats(
    pbp: pd.DataFrame,
    *,
    focus_team: str,                 # tri-code of the team whose combos you want (e.g., "MTL")
    n_team: int = 2,                 # size of focus-team combos
    m_opp: int  = 0,                 # size of opponent combos (0 => aggregate vs ANY)
    min_TOI: int = 15,               # minimum seconds to keep a row
    include_goalies: bool = False,   # include goalies in combos/on-ice attributions (strength still excludes them)
    rates: bool = False,             # add per-60 for the key fields
    xg_col_candidates=("xG","xg","shot_xg","xg_shot")
) -> pd.DataFrame:
    """
    Compute on-ice stats for combinations of players on `focus_team`, optionally
    against combinations of size `m_opp` from the opponent, grouped by strength.

    Required columns in `pbp`:
      'Event','elapsedTime','eventTeam'  (all rows)
      'player1Id','player1Name','isGoalie' (for ON/OFF rows)

    Events handled:
      GOAL/SHOT/MISS/BLOCK -> CF/CA, FF/FA, SF/SA, GF/GA, xGF/xGA
      PENL                 -> PF/PA   (eventTeam is penalized team)
    """
    # --- prep ---
    pbp = _ensure_legacy_event_columns(pbp)
    need_cols = ['Event','elapsedTime','eventTeam']
    for c in need_cols:
        if c not in pbp.columns:
            raise ValueError(f"pbp must contain column '{c}'")
    xg_col = next((c for c in xg_col_candidates if c in pbp.columns), None)

    df = pbp.copy()
    # gameplay rows BEFORE roster changes at the same timestamp; OFF before ON
    df['_chg'] = np.where(df['Event'].isin(['OFF','ON']), 1, 0)
    df['_off_on'] = np.where(df['Event'].eq('OFF'), 0, np.where(df['Event'].eq('ON'), 1, 2))
    df = df.sort_values(['elapsedTime','_chg','_off_on'], kind='mergesort')

    # teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)
    other = {t1: t2, t2: t1}
    if focus_team not in (t1, t2):
        raise ValueError(f"focus_team must be one of {t1},{t2}")

    opp_team = other[focus_team]

    # on-ice tracking (skaters for strength; goalies optional for combo membership)
    sk_on  = {t1: set(), t2: set()}
    g_on   = {t1: set(), t2: set()}
    player_info = {}  # pid -> (name, team)

    # helpers
    def strength_label():
        l = len(sk_on[t1]); r = len(sk_on[t2])
        g1 = len(g_on[t1]) > 0; g2 = len(g_on[t2]) > 0
        return f"{l}{'' if g1 else '*'}v{r}{'' if g2 else '*'}"

    def players_for_combo(team):
        base = list(sk_on[team])
        if include_goalies:
            base += list(g_on[team])
        return base

    # accumulators: (team_combo_ids, opp_combo_ids_or_None, strength) -> stats
    TOI = defaultdict(float)
    ST  = defaultdict(lambda: defaultdict(float))

    def add_toi_and_stats(dt, str_lab, play=None):
        """
        dt >= 0 seconds for the open interval.
        play: dict with keys (type, for_team, xg) for shots/goals/miss/block/penl,
              or None to just accrue time.
        """
        team_players = players_for_combo(focus_team)
        opp_players  = players_for_combo(opp_team)

        if len(team_players) < n_team:
            return  # not enough on-ice to form the requested combo size
        if m_opp > 0 and len(opp_players) < m_opp:
            return

        team_combos = list(combinations(sorted(team_players), n_team))
        if m_opp == 0:
            opp_combos = [None]  # aggregate vs any
        else:
            opp_combos = list(combinations(sorted(opp_players), m_opp))

        for tc in team_combos:
            for oc in opp_combos:
                key = (tc, oc, str_lab)
                if dt > 0:
                    TOI[key] += dt

                if play is None:
                    continue

                ptype = play['type']
                for_team = play['for_team']
                xg = play.get('xg', 0.0)

                # map to FOR/AGAINST from focus_team perspective
                if ptype in ('GOAL','SHOT','MISS','BLOCK'):
                    # who is on offense?
                    if ptype == 'BLOCK':
                        off = other[for_team]      # eventTeam is blocking team
                        # block is still a Corsi attempt *for* the offense
                        is_block, _is_miss = True, False
                        is_goal, is_shot = False, False
                        xg_eff = 0.0
                    else:
                        off = for_team
                        is_goal = (ptype == 'GOAL')
                        is_shot = (ptype in ('SHOT','GOAL'))
                        is_block = False
                        xg_eff = xg

                    # if offense is focus_team, it's FOR; else AGAINST
                    if off == focus_team:
                        ST[key]['CF'] += 1
                        if not is_block: ST[key]['FF'] += 1
                        if is_shot:      ST[key]['SF'] += 1
                        if is_goal:      ST[key]['GF'] += 1
                        ST[key]['xGF'] += xg_eff
                    else:
                        ST[key]['CA'] += 1
                        if not is_block: ST[key]['FA'] += 1
                        if is_shot:      ST[key]['SA'] += 1
                        if is_goal:      ST[key]['GA'] += 1
                        ST[key]['xGA'] += xg_eff

                elif ptype == 'PENL':
                    penalized = for_team
                    if penalized == focus_team:
                        ST[key]['PA'] += 1
                    else:
                        ST[key]['PF'] += 1

    # sweep timeline
    times = df['elapsedTime'].dropna().astype(int).unique()
    prev_t = 0
    for ts in times:
        str_lab = strength_label()

        # 1) plays at ts
        plays = df[(df['elapsedTime']==ts) & (~df['Event'].isin(['ON','OFF']))]
        if not plays.empty:
            for _, row in plays.iterrows():
                evt = str(row['Event'])
                team = row.get('eventTeam')
                if team not in (t1, t2):
                    continue
                payload = None
                if evt in ('GOAL','SHOT','MISS'):
                    xg = float(row[xg_col]) if xg_col and pd.notna(row.get(xg_col)) else 0.0
                    payload = {'type': evt, 'for_team': team, 'xg': xg}
                elif evt == 'BLOCK':
                    payload = {'type': 'BLOCK', 'for_team': team}  # team is blocking
                elif evt in ('PENL','PEN','PENALTY'):
                    payload = {'type': 'PENL', 'for_team': team}    # penalized
                if payload:
                    add_toi_and_stats(0, str_lab, payload)

        # 2) accumulate TOI prev_t -> ts
        if ts > prev_t:
            add_toi_and_stats(ts - prev_t, str_lab, None)
            prev_t = ts

        # 3) apply roster changes at ts (OFF then ON; already ordered)
        chg = df[(df['elapsedTime']==ts) & (df['Event'].isin(['ON','OFF']))]
        for _, r in chg.iterrows():
            team = r.get('eventTeam'); pid = r.get('player1Id')
            if pd.isna(team) or pd.isna(pid):
                continue
            pid = int(pid)
            player_info[pid] = (r.get('player1Name', str(pid)), team)
            is_g = int(r.get('isGoalie', 0)) == 1
            if r['Event'] == 'OFF':
                (g_on if is_g else sk_on)[team].discard(pid)
            else:
                (g_on if is_g else sk_on)[team].add(pid)

    # close final segment
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        add_toi_and_stats(game_end - prev_t, strength_label(), None)

    # --- build output ---
    rows = []
    for (tc, oc, s), sec in TOI.items():
        if sec < min_TOI:
            continue
        # pretty labels
        def lab(ids):
            if ids is None: return "ANY"
            names = [player_info[i][0] if i in player_info else str(i) for i in ids]
            return " / ".join(names)
        team_combo_names = lab(tc)
        opp_combo_names  = lab(oc)

        row = {
            'team': focus_team,
            'opp': opp_team,
            'team_combo_ids': tuple(tc),
            'opp_combo_ids': None if oc is None else tuple(oc),
            'team_combo': team_combo_names,
            'opp_combo': opp_combo_names,
            'strength': s,
            'seconds': sec,
            'minutes': sec/60.0,
            # standard stats (init to 0)
            'CF':0,'CA':0,'FF':0,'FA':0,'SF':0,'SA':0,'GF':0,'GA':0,'xGF':0.0,'xGA':0.0,'PF':0,'PA':0
        }
        for k, v in ST[(tc, oc, s)].items():
            row[k] = v
        rows.append(row)

    out = pd.DataFrame(rows)
    if out.empty:
        # Return the schema even if nothing meets min_TOI
        return pd.DataFrame(columns=[
            'team','opp','team_combo_ids','opp_combo_ids','team_combo','opp_combo','strength',
            'seconds','minutes','CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA'
        ])

    # per-60 (optional)
    if rates:
        denom = out['seconds'].replace(0, np.nan) / 3600.0
        for f in ('CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA'):
            out[f + '_per60'] = out[f] / denom
        out = out.fillna({c:0 for c in out.columns if c.endswith('_per60')})

    # nice ordering
    base_cols = ['team','opp','team_combo','opp_combo','strength','seconds','minutes',
                 'CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA']
    rate_cols = [c for c in out.columns if c.endswith('_per60')]
    out = out.sort_values(['strength','team_combo','opp_combo']).reset_index(drop=True)
    return out[base_cols + rate_cols]


def combo_on_ice_stats_both_teams(
    pbp: pd.DataFrame,
    *,
    n_team: int = 2,
    m_opp: int  = 0,            # 0 => vs ANY opponent mix
    min_TOI: int = 15,          # seconds
    include_goalies: bool = False,
    rates: bool = False,
    xg_col_candidates=("xG","xg","shot_xg","xg_shot"),
    player_df: pd.DataFrame | None = None,   # to enrich Name/Position/Number/Headshot
) -> pd.DataFrame:
    """
    On-ice combo stats for BOTH teams with exploded player columns for both sides.

    Required in `pbp`:
      - All rows: ['Event','elapsedTime','eventTeam']
      - ON/OFF rows: add ['player1Id','player1Name','isGoalie'] (isGoalie in {0,1})

    Event assumptions (typical NHL):
      - GOAL/SHOT/MISS: eventTeam = shooting team
      - BLOCK: eventTeam = blocking (defending) team; attempt credited to the OTHER team
      - PENL: eventTeam = penalized team (PF for opponents, PA for penalized)

    Returns one row per (team combo vs opp combo/ANY, strength, team) with:
      TOI, CF/CA, FF/FA, SF/SA, xGF/xGA, GF/GA, PF/PA, optional per-60,
      and exploded player columns for both sides:
        player1..N (Id, Name, Position, Number, Headshot)
        oppPlayer1..M (same fields; empty if m_opp == 0)
    """
    # ---- prep/order ----------------------------------------------------------
    pbp = _ensure_legacy_event_columns(pbp)
    for c in ('Event','elapsedTime','eventTeam'):
        if c not in pbp.columns:
            raise ValueError(f"pbp must contain column '{c}'")

    xg_col = next((c for c in xg_col_candidates if c in pbp.columns), None)

    df = pbp.copy()

    # At identical timestamps: (1) gameplay rows, (2) OFF, (3) ON
    df['_chg'] = np.where(df['Event'].isin(['OFF','ON']), 1, 0)
    df['_off_on'] = np.where(df['Event'].eq('OFF'), 0,
                      np.where(df['Event'].eq('ON'), 1, 2))
    df = df.sort_values(['elapsedTime','_chg','_off_on'], kind='mergesort')

    # identify teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)
    other = {t1: t2, t2: t1}

    # on-ice tracking
    sk_on = {t1: set(), t2: set()}     # skaters only (used for strength counts)
    g_on  = {t1: set(), t2: set()}     # goalies

    # player metadata maps -----------------------------------------------------
    # pid -> dict(name, team, pos, number, headshot)
    player_info: dict[int, dict] = {}
    pos_map: dict[int, str] = {}

    if player_df is not None and len(player_df):
        # Try to find likely column names (flexible to your inputs)
        id_col   = next((c for c in ['player1Id','playerId','id'] if c in player_df.columns), None)
        team_col = next((c for c in ['eventTeam','team','Team'] if c in player_df.columns), None)
        pos_col  = next((c for c in ['position','positionCode','pos','Position'] if c in player_df.columns), None)
        num_col  = next((c for c in ['sweaterNumber','number','jerseyNumber'] if c in player_df.columns), None)
        name_col = next((c for c in ['fullName','player1Name','Player','name'] if c in player_df.columns), None)
        head_col = next((c for c in ['headshot','Headshot'] if c in player_df.columns), None)

        for _, r in player_df.dropna(subset=[id_col]).iterrows():
            pid = int(r[id_col])
            tm  = r.get(team_col)
            # Normalize position to one of F/D/G if possible
            raw_pos = r.get(pos_col)
            pos = str(raw_pos).upper()[:1] if pd.notna(raw_pos) else None
            pos = pos if pos in ('D','G') else 'F'
            num = int(r[num_col]) if (num_col and pd.notna(r.get(num_col))) else None
            nm  = str(r[name_col]) if (name_col and pd.notna(r.get(name_col))) else None
            hd  = str(r[head_col]) if (head_col and pd.notna(r.get(head_col))) else None

            player_info[pid] = {
                'name': nm,
                'team': tm,
                'pos': pos,
                'number': num,
                'headshot': hd
            }
            pos_map[pid] = pos

    # also capture names/teams from ON/OFF rows if not in player_df
    def remember_player_from_change_row(r):
        pid = r.get('player1Id')
        if pd.isna(pid): return
        pid = int(pid)
        if pid not in player_info:
            player_info[pid] = {
                'name': r.get('player1Name', str(pid)),
                'team': r.get('eventTeam'),
                'pos': pos_map.get(pid, None),
                'number': player_info.get(pid, {}).get('number', None),
                'headshot': player_info.get(pid, {}).get('headshot', None)
            }

    # helpers ------------------------------------------------------------------
    def strength_label():
        l = len(sk_on[t1]); r = len(sk_on[t2])
        g1 = len(g_on[t1]) > 0; g2 = len(g_on[t2]) > 0
        return f"{l}{'' if g1 else '*'}v{r}{'' if g2 else '*'}"

    def on_ice_players(team):
        base = list(sk_on[team])
        if include_goalies:
            base += list(g_on[team])
        return base

    # accumulators: key = (focus_team, team_combo_ids, opp_combo_ids_or_None, strength)
    TOI = defaultdict(float)
    ST  = defaultdict(lambda: defaultdict(float))  # stats

    def add_toi_for_both(dt, s):
        # Attribute time to both sides' combo rows
        for focus in (t1, t2):
            opp = other[focus]
            tp = on_ice_players(focus)
            op = on_ice_players(opp)
            if len(tp) < n_team:
                continue
            if m_opp > 0 and len(op) < m_opp:
                continue
            t_combos = list(combinations(sorted(tp), n_team))
            o_combos = [None] if m_opp == 0 else list(combinations(sorted(op), m_opp))
            for tc in t_combos:
                for oc in o_combos:
                    TOI[(focus, tc, oc, s)] += dt

    def add_play_for_both(evt, evt_team, xg_val, s):
        # Attribute a play to both sides' rows
        if evt not in ('GOAL','SHOT','MISS','BLOCK','PENL','PEN','PENALTY'):
            return
        for focus in (t1, t2):
            opp = other[focus]
            tp = on_ice_players(focus)
            op = on_ice_players(opp)
            if len(tp) < n_team:
                continue
            if m_opp > 0 and len(op) < m_opp:
                continue
            t_combos = list(combinations(sorted(tp), n_team))
            o_combos = [None] if m_opp == 0 else list(combinations(sorted(op), m_opp))

            if evt in ('GOAL','SHOT','MISS','BLOCK'):
                if evt == 'BLOCK':
                    # eventTeam is the blocking team; offense is the other
                    off = other[evt_team]
                    is_block, is_shot, is_goal = True, False, False
                    xg_eff = 0.0
                else:
                    off = evt_team
                    is_goal = (evt == 'GOAL')
                    is_shot = (evt in ('SHOT','GOAL'))
                    is_block = False
                    xg_eff = float(xg_val) if xg_val is not None else 0.0

                for tc in t_combos:
                    for oc in o_combos:
                        key = (focus, tc, oc, s)
                        if off == focus:
                            ST[key]['CF'] += 1
                            if not is_block: ST[key]['FF'] += 1
                            if is_shot:      ST[key]['SF'] += 1
                            if is_goal:      ST[key]['GF'] += 1
                            ST[key]['xGF'] += xg_eff
                        else:
                            ST[key]['CA'] += 1
                            if not is_block: ST[key]['FA'] += 1
                            if is_shot:      ST[key]['SA'] += 1
                            if is_goal:      ST[key]['GA'] += 1
                            ST[key]['xGA'] += xg_eff

            else:  # penalties
                penalized = evt_team
                for tc in t_combos:
                    for oc in o_combos:
                        key = (focus, tc, oc, s)
                        if penalized == focus:
                            ST[key]['PA'] += 1
                        else:
                            ST[key]['PF'] += 1

    # ---- timeline sweep ------------------------------------------------------
    times = df['elapsedTime'].dropna().astype(int).unique()
    prev_t = 0

    for ts in times:
        s = strength_label()

        # Play events at ts (use current on-ice state)
        plays = df[(df['elapsedTime']==ts) & (~df['Event'].isin(['ON','OFF']))]
        if not plays.empty:
            for _, r in plays.iterrows():
                evt = str(r['Event'])
                team = r.get('eventTeam')
                if team not in (t1, t2):
                    continue
                xg_val = float(r[xg_col]) if xg_col and pd.notna(r.get(xg_col)) else None
                add_play_for_both(evt, team, xg_val, s)

        # TOI from prev_t -> ts
        if ts > prev_t:
            add_toi_for_both(ts - prev_t, s)
            prev_t = ts

        # Apply OFF/ON at ts (already ordered: OFF then ON)
        chg = df[(df['elapsedTime']==ts) & (df['Event'].isin(['ON','OFF']))]
        for _, r in chg.iterrows():
            team = r.get('eventTeam'); pid = r.get('player1Id')
            if pd.isna(team) or pd.isna(pid):
                continue
            remember_player_from_change_row(r)
            pid = int(pid)
            is_g = int(r.get('isGoalie', 0)) == 1
            if r['Event'] == 'OFF':
                (g_on if is_g else sk_on)[team].discard(pid)
            else:
                (g_on if is_g else sk_on)[team].add(pid)

    # Close final segment
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        add_toi_for_both(game_end - prev_t, strength_label())

    # -------- build base output ---------------------------------------------
    def combo_label(ids):
        return " / ".join(
            (player_info[i]['name'] if i in player_info and player_info[i].get('name') else str(i))
            for i in ids
        )

    def combo_pos(ids):
        cnt = {'F':0,'D':0,'G':0}
        for i in ids:
            p = pos_map.get(i)
            if p in cnt: cnt[p] += 1
        parts = []
        if cnt['F']: parts.append(f"{cnt['F']}F")
        if cnt['D']: parts.append(f"{cnt['D']}D")
        if cnt['G']: parts.append(f"{cnt['G']}G")
        return "".join(parts)

    rows = []
    for (focus, tc, oc, s), sec in TOI.items():
        if sec < min_TOI:
            continue
        opp = other[focus]
        row = {
            'team': focus,
            'opp': opp,
            'team_combo_ids': tuple(tc),
            'opp_combo_ids': None if oc is None else tuple(oc),
            'team_combo': combo_label(tc),
            'opp_combo': "ANY" if oc is None else combo_label(oc),
            'team_combo_pos': combo_pos(tc) if pos_map else "",
            'opp_combo_pos': "" if oc is None else (combo_pos(oc) if pos_map else ""),
            'strength': s,
            'seconds': float(sec),
            'minutes': float(sec)/60.0,
            # standard stats initialized to 0
            'CF':0,'CA':0,'FF':0,'FA':0,'SF':0,'SA':0,'GF':0,'GA':0,'xGF':0.0,'xGA':0.0,'PF':0,'PA':0
        }
        row.update(ST[(focus, tc, oc, s)])
        rows.append(row)

    out = pd.DataFrame(rows)
    if out.empty:
        # return schema with exploded cols
        cols = ['team','opp','team_combo','opp_combo','team_combo_pos','opp_combo_pos','strength',
                'seconds','minutes','CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA']
        for i in range(1, n_team+1):
            cols += [f'player{i}Id', f'player{i}Name', f'player{i}Position', f'player{i}Number', f'player{i}Headshot']
        if m_opp > 0:
            for j in range(1, m_opp+1):
                cols += [f'oppPlayer{j}Id', f'oppPlayer{j}Name', f'oppPlayer{j}Position', f'oppPlayer{j}Number', f'oppPlayer{j}Headshot']
        return pd.DataFrame(columns=cols)

    # -------- explode player columns (both sides) ---------------------------
    def explode_side(df_in: pd.DataFrame, id_col: str, prefix: str, size: int):
        df_out = df_in.copy()
        for i in range(size):
            col_id = f'{prefix}{i+1}Id'
            col_nm = f'{prefix}{i+1}Name'
            col_ps = f'{prefix}{i+1}Position'
            col_nb = f'{prefix}{i+1}Number'
            col_hd = f'{prefix}{i+1}Headshot'

            df_out[col_id] = df_out[id_col].apply(lambda ids, i=i: ids[i] if ids and len(ids) > i else np.nan)
            # map metadata
            df_out[col_nm] = df_out[col_id].map(lambda pid: player_info.get(pid, {}).get('name') if pd.notna(pid) else np.nan)
            df_out[col_ps] = df_out[col_id].map(lambda pid: player_info.get(pid, {}).get('pos') if pd.notna(pid) else np.nan)
            df_out[col_nb] = df_out[col_id].map(lambda pid: player_info.get(pid, {}).get('number') if pd.notna(pid) else np.nan)
            df_out[col_hd] = df_out[col_id].map(lambda pid: player_info.get(pid, {}).get('headshot') if pd.notna(pid) else np.nan)
        return df_out

    out = explode_side(out, 'team_combo_ids', 'player', n_team)
    if m_opp > 0:
        out = explode_side(out, 'opp_combo_ids', 'oppPlayer', m_opp)

    # per-60 (optional)
    if rates:
        denom = out['seconds'].replace(0, np.nan) / 3600.0
        for f in ('CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA'):
            out[f + '_per60'] = out[f] / denom
        out = out.fillna({c:0 for c in out.columns if c.endswith('_per60')})

    # final tidy ordering
    base_cols = ['team','opp','team_combo','opp_combo','team_combo_pos','opp_combo_pos',
                 'strength','seconds','minutes',
                 'CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA']
    rate_cols = [c for c in out.columns if c.endswith('_per60')]
    team_player_cols = sum(([f'player{i}Id', f'player{i}Name', f'player{i}Position', f'player{i}Number', f'player{i}Headshot'] for i in range(1, n_team+1)), [])
    opp_player_cols  = sum(([f'oppPlayer{j}Id', f'oppPlayer{j}Name', f'oppPlayer{j}Position', f'oppPlayer{j}Number', f'oppPlayer{j}Headshot'] for j in range(1, m_opp+1)), []) if m_opp>0 else []

    # keep ids arrays for debugging; drop at the end if you don't need them
    ordered = base_cols + rate_cols + team_player_cols + opp_player_cols + ['team_combo_ids','opp_combo_ids']
    out = out[ordered].sort_values(['team','strength','team_combo','opp_combo']).reset_index(drop=True)
    return out


def team_strength_aggregates(
    pbp: pd.DataFrame,
    *,
    include_goalies: bool = False,
    rates: bool = False,
    min_TOI: int = 0,                       # filter out team-strength rows with < this many seconds
    xg_col_candidates=("xG","xg","shot_xg","xg_shot"),
) -> pd.DataFrame:
    """
    Aggregate BOTH teams' on-ice stats at the TEAM x STRENGTH level.

    Expects the same pbp schema as combo_on_ice_stats_both_teams:
      - General: ['Event','elapsedTime','eventTeam']
      - ON/OFF rows include: ['player1Id','player1Name','isGoalie'] (isGoalie in {0,1})

    Event semantics (NHL-style):
      - GOAL/SHOT/MISS: eventTeam is the SHOOTING team
      - BLOCK: eventTeam is the BLOCKING team; credit the attempt to the OTHER team
      - PENL/PEN/PENALTY: eventTeam is the penalized team (PF for opponents, PA for penalized)

    Returns one row per (team, strength) with TOI and standard counts; optional per-60 columns.
    """
    # --- basic checks & prep
    pbp = _ensure_legacy_event_columns(pbp)
    for c in ('Event','elapsedTime','eventTeam'):
        if c not in pbp.columns:
            raise ValueError(f"pbp must contain column '{c}'")
    xg_col = next((c for c in xg_col_candidates if c in pbp.columns), None)

    df = pbp.copy()

    # Ensure correct ordering at identical timestamps: gameplay rows, then OFF, then ON
    df['_chg'] = np.where(df['Event'].isin(['OFF','ON']), 1, 0)
    df['_off_on'] = np.where(df['Event'].eq('OFF'), 0,
                      np.where(df['Event'].eq('ON'), 1, 2))
    df = df.sort_values(['elapsedTime','_chg','_off_on'], kind='mergesort')

    # identify the two teams
    teams = df['eventTeam'].dropna().unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)
    other = {t1: t2, t2: t1}

    # track on-ice skaters/goalies by team
    sk_on = {t1: set(), t2: set()}
    g_on  = {t1: set(), t2: set()}

    # helpers
    def strength_label():
        l = len(sk_on[t1]); r = len(sk_on[t2])
        g1 = len(g_on[t1]) > 0; g2 = len(g_on[t2]) > 0
        # add '*' if no goalie on that side (optional but handy for pulled-goalie states)
        return f"{l}{'' if g1 else '*'}v{r}{'' if g2 else '*'}"

    # accumulators keyed by (team, strength)
    TOI = defaultdict(float)
    ST  = defaultdict(lambda: defaultdict(float))

    def add_toi(dt, s):
        TOI[(t1, s)] += dt
        TOI[(t2, s)] += dt

    def add_play(evt, evt_team, xg_val, s):
        if evt not in ('GOAL','SHOT','MISS','BLOCK','PENL','PEN','PENALTY'):
            return

        if evt in ('GOAL','SHOT','MISS','BLOCK'):
            if evt == 'BLOCK':
                # blocking team recorded; attempt belongs to the other team
                off = other[evt_team]
                is_goal = False
                is_shot = False
                is_block = True
                xg_eff = 0.0
            else:
                off = evt_team
                is_goal = (evt == 'GOAL')
                is_shot = (evt in ('SHOT','GOAL'))
                is_block = False
                xg_eff = float(xg_val) if xg_val is not None else 0.0

            def push(team_key, for_offense: bool):
                if for_offense:
                    ST[(team_key, s)]['CF'] += 1
                    if not is_block: ST[(team_key, s)]['FF'] += 1
                    if is_shot:      ST[(team_key, s)]['SF'] += 1
                    if is_goal:      ST[(team_key, s)]['GF'] += 1
                    ST[(team_key, s)]['xGF'] += xg_eff
                else:
                    ST[(team_key, s)]['CA'] += 1
                    if not is_block: ST[(team_key, s)]['FA'] += 1
                    if is_shot:      ST[(team_key, s)]['SA'] += 1
                    if is_goal:      ST[(team_key, s)]['GA'] += 1
                    ST[(team_key, s)]['xGA'] += xg_eff

            # offense team gets "for", defense gets "against"
            push(off, True)
            push(other[off], False)

        else:
            # penalties: eventTeam is penalized
            penalized = evt_team
            ST[(penalized, s)]['PA'] += 1
            ST[(other[penalized], s)]['PF'] += 1

    # ---- sweep the timeline
    times = df['elapsedTime'].dropna().astype(int).unique()
    prev_t = 0

    for ts in times:
        s = strength_label()

        # apply all non-ON/OFF events at ts
        plays = df[(df['elapsedTime']==ts) & (~df['Event'].isin(['ON','OFF']))]
        if not plays.empty:
            for _, r in plays.iterrows():
                evt = str(r['Event'])
                team = r.get('eventTeam')
                if team not in (t1, t2):
                    continue
                xg_val = float(r[xg_col]) if xg_col and pd.notna(r.get(xg_col)) else None
                add_play(evt, team, xg_val, s)

        # accrue TOI from prev_t to ts
        if ts > prev_t:
            add_toi(ts - prev_t, s)
            prev_t = ts

        # process OFF then ON at ts (already ordered)
        chg = df[(df['elapsedTime']==ts) & (df['Event'].isin(['ON','OFF']))]
        for _, r in chg.iterrows():
            team = r.get('eventTeam'); pid = r.get('player1Id')
            if pd.isna(team) or pd.isna(pid):
                continue
            pid = int(pid)
            is_g = int(r.get('isGoalie', 0)) == 1
            if r['Event'] == 'OFF':
                (g_on if is_g else sk_on)[team].discard(pid)
            else:
                (g_on if is_g else sk_on)[team].add(pid)

    # close final segment
    game_end = int(df['elapsedTime'].max())
    if game_end > prev_t:
        add_toi(game_end - prev_t, strength_label())

    # ---- build output
    rows = []
    for (team, s), sec in TOI.items():
        if sec < min_TOI:
            continue
        row = {
            'team': team,
            'opp': other[team],
            'strength': s,
            'seconds': float(sec),
            'minutes': float(sec)/60.0,
            'CF':0,'CA':0,'FF':0,'FA':0,'SF':0,'SA':0,'GF':0,'GA':0,
            'xGF':0.0,'xGA':0.0,'PF':0,'PA':0
        }
        row.update(ST[(team, s)])
        rows.append(row)

    out = pd.DataFrame(rows)
    if out.empty:
        return pd.DataFrame(columns=[
            'team','opp','strength','seconds','minutes',
            'CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA'
        ])

    # optional per-60s
    if rates:
        denom_hours = out['seconds'].replace(0, np.nan) / 3600.0
        for f in ('CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA'):
            out[f + '_per60'] = out[f] / denom_hours
        out = out.fillna({c:0 for c in out.columns if c.endswith('_per60')})

    # tidy order
    base_cols = ['team','opp','strength','seconds','minutes',
                 'CF','CA','FF','FA','SF','SA','GF','GA','xGF','xGA','PF','PA']
    rate_cols = [c for c in out.columns if c.endswith('_per60')]
    out = out[base_cols + rate_cols].sort_values(['team','strength']).reset_index(drop=True)

    return out
