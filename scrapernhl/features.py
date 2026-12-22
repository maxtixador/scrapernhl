"""Feature-engineering helpers for analytics and ML workflows."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import polars as pl

from .dataset import (
    GameBundle,
    _apply_column_style,
    _coerce_object_cols_for_polars,
    _separate_shift_duration,
    benchmark_historical_engines,
    build_dataset_manifest,
    build_historical_table,
    normalize_table,
)
from .schema import DatasetManifest, FeatureSetSpec, TargetSpec
from .transform import _time_to_seconds  # single source of truth


@dataclass(slots=True)
class PBPAnalyticsTables:
    """Named NHL analytics tables derived from one `game_pbp()` DataFrame."""

    toi_by_strength: pd.DataFrame
    toi_by_player_and_strength: pd.DataFrame
    toi_by_player_and_score_state: pd.DataFrame
    on_ice_stats_by_player_strength: pd.DataFrame
    combo_on_ice_stats: pd.DataFrame
    combo_on_ice_stats_both_teams: pd.DataFrame
    team_strength_aggregates: pd.DataFrame
    team_strength_score_state_aggregates: pd.DataFrame
    score_adjusted_team_strength_aggregates: pd.DataFrame

    @property
    def tables(self) -> dict[str, pd.DataFrame]:
        return {
            "toi_by_strength": self.toi_by_strength,
            "toi_by_player_and_strength": self.toi_by_player_and_strength,
            "toi_by_player_and_score_state": self.toi_by_player_and_score_state,
            "on_ice_stats_by_player_strength": self.on_ice_stats_by_player_strength,
            "combo_on_ice_stats": self.combo_on_ice_stats,
            "combo_on_ice_stats_both_teams": self.combo_on_ice_stats_both_teams,
            "team_strength_aggregates": self.team_strength_aggregates,
            "team_strength_score_state_aggregates": self.team_strength_score_state_aggregates,
            "score_adjusted_team_strength_aggregates": self.score_adjusted_team_strength_aggregates,
        }


@dataclass(slots=True)
class HistoricalPBPAnalyticsTables:
    """Aggregated NHL analytics tables across many games."""

    toi_by_strength: pd.DataFrame
    toi_by_player_and_strength: pd.DataFrame
    toi_by_player_and_score_state: pd.DataFrame
    on_ice_stats_by_player_strength: pd.DataFrame
    combo_on_ice_stats: pd.DataFrame
    combo_on_ice_stats_both_teams: pd.DataFrame
    team_strength_aggregates: pd.DataFrame
    team_strength_score_state_aggregates: pd.DataFrame
    score_adjusted_team_strength_aggregates: pd.DataFrame

    @property
    def tables(self) -> dict[str, pd.DataFrame]:
        return {
            "toi_by_strength": self.toi_by_strength,
            "toi_by_player_and_strength": self.toi_by_player_and_strength,
            "toi_by_player_and_score_state": self.toi_by_player_and_score_state,
            "on_ice_stats_by_player_strength": self.on_ice_stats_by_player_strength,
            "combo_on_ice_stats": self.combo_on_ice_stats,
            "combo_on_ice_stats_both_teams": self.combo_on_ice_stats_both_teams,
            "team_strength_aggregates": self.team_strength_aggregates,
            "team_strength_score_state_aggregates": self.team_strength_score_state_aggregates,
            "score_adjusted_team_strength_aggregates": self.score_adjusted_team_strength_aggregates,
        }


def _normalize_toi_player_score_state(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize score-state TOI output to stable dtypes/order."""
    if df.empty:
        return df.copy()
    out = df.copy()
    for col in ("player1_id", "score_diff", "seconds", "minutes"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    if "player1_id" in out.columns:
        out["player1_id"] = out["player1_id"].astype("Int64")
    if "score_diff" in out.columns:
        out["score_diff"] = out["score_diff"].astype("Int64")
    if "seconds" in out.columns:
        out["seconds"] = out["seconds"].astype("Float64")
    if "minutes" in out.columns:
        out["minutes"] = out["minutes"].astype("Float64")
    ordered = [
        "player1_id", "player1_name", "event_team",
        "score_diff", "score_state", "seconds", "minutes",
    ]
    existing = [col for col in ordered if col in out.columns]
    remaining = [col for col in out.columns if col not in existing]
    return out[existing + remaining]


DEFAULT_SCORE_ADJUSTMENT_WEIGHTS: dict[str, dict[str, float]] = {
    "leading": {"for": 1.05, "against": 0.95},
    "tied": {"for": 1.0, "against": 1.0},
    "trailing": {"for": 0.95, "against": 1.05},
}

_CANONICAL_EVENTTYPE_TO_LEGACY_EVENT = {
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
    "is_goalie": "isGoalie",
    "is_home": "isHome",
    "game_strength": "gameStrength",
}


def _normalize_analytics_table(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Normalize one analytics table through the shared schema registry."""
    return normalize_table(df, table_name)


def _ensure_legacy_event_aliases(df: pd.DataFrame) -> pd.DataFrame:
    """Backfill legacy event aliases from canonical game_pbp() columns."""
    out = df.copy()
    for snake, internal in _SNAKE_TO_INTERNAL_COLUMNS.items():
        if internal not in out.columns and snake in out.columns:
            out[internal] = out[snake]
    if "Event" not in out.columns and "eventType" in out.columns:
        event_type = out["eventType"].fillna("").astype(str).str.lower()
        out["Event"] = event_type.map(_CANONICAL_EVENTTYPE_TO_LEGACY_EVENT).fillna(event_type.str.upper())
    if "Per" not in out.columns and "period" in out.columns:
        out["Per"] = pd.to_numeric(out["period"], errors="coerce").astype("Int64")
    if "Time" not in out.columns and "timeInPeriod" in out.columns:
        out["Time"] = out["timeInPeriod"]
    return out


def _attach_game_id(df: pd.DataFrame, game_id: object | None) -> pd.DataFrame:
    """Attach game_id to a derived analytics table when missing."""
    if df.empty or game_id is None or "game_id" in df.columns:
        return df.copy()
    out = df.copy()
    out.insert(0, "game_id", game_id)
    return out


def _aggregate_analytics_table(
    frames: list[pd.DataFrame],
    group_cols: list[str],
    *,
    recompute_minutes: bool = True,
) -> pd.DataFrame:
    """Aggregate one analytics table across many games."""
    non_empty = [frame.copy() for frame in frames if not frame.empty]
    if not non_empty:
        return pd.DataFrame()

    combined = pd.concat(non_empty, ignore_index=True)
    game_col = "game_id" if "game_id" in combined.columns else None
    group_present = [col for col in group_cols if col in combined.columns]
    numeric_cols = [
        col
        for col in combined.columns
        if col not in set(group_present + ([game_col] if game_col else []))
        and pd.api.types.is_numeric_dtype(combined[col])
        and not col.endswith("_per60")
    ]
    agg_spec: dict[str, str] = dict.fromkeys(numeric_cols, "sum")
    if game_col:
        agg_spec[game_col] = "nunique"

    out = combined.groupby(group_present, dropna=False, as_index=False).agg(agg_spec)
    if game_col and game_col in out.columns:
        out = out.rename(columns={game_col: "games_played"})
        out["games_played"] = pd.to_numeric(out["games_played"], errors="coerce").astype("Int64")

    if recompute_minutes and "seconds" in out.columns:
        out["seconds"] = pd.to_numeric(out["seconds"], errors="coerce").astype("Float64")
        out["minutes"] = (out["seconds"] / 60.0).astype("Float64")

    base_rate_fields = ("CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA")
    if "seconds" in out.columns:
        denom = pd.to_numeric(out["seconds"], errors="coerce").replace(0, np.nan) / 3600.0
        for field in base_rate_fields:
            if field in out.columns:
                out[f"{field}_per60"] = (pd.to_numeric(out[field], errors="coerce") / denom).fillna(0).astype("Float64")

    return out


def _strength_for_team(
    team: str,
    t1: str,
    t2: str,
    skaters_on: dict[str, set[int]],
    goalies_on: dict[str, set[int]],
) -> str:
    """Return game-strength label from one team's perspective."""
    opp = t2 if team == t1 else t1
    team_goalie = len(goalies_on[team]) > 0
    opp_goalie = len(goalies_on[opp]) > 0
    left = f"{len(skaters_on[team])}{'' if team_goalie else '*'}"
    right = f"{len(skaters_on[opp])}{'' if opp_goalie else '*'}"
    return f"{left}v{right}"


def _state_from_diff(score_diff: int) -> str:
    if score_diff > 0:
        return "leading"
    if score_diff < 0:
        return "trailing"
    return "tied"


def build_team_strength_score_state_aggregates(
    pbp_df: pd.DataFrame,
    *,
    xg_col_candidates: tuple[str, ...] = ("xG", "xg", "shot_xg", "xg_shot"),
) -> pd.DataFrame:
    """Build team/strength aggregates split by score differential and score state.

    This is the raw table behind score-adjusted aggregates. It preserves the
    score-state split explicitly instead of silently adjusting the base table.
    """
    if pbp_df.empty:
        return pd.DataFrame()

    pbp_df = _ensure_legacy_event_aliases(pbp_df)

    for column in ("Event", "elapsedTime", "eventTeam"):
        if column not in pbp_df.columns:
            raise ValueError(f"pbp_df must contain column '{column}'")

    df = pbp_df.copy()
    teams = df["eventTeam"].dropna().astype(str).unique().tolist()
    if len(teams) != 2:
        raise ValueError(f"Expected 2 teams, found {len(teams)}: {teams}")
    t1, t2 = sorted(teams)
    other = {t1: t2, t2: t1}

    xg_col = next((col for col in xg_col_candidates if col in df.columns), None)
    df["_chg"] = np.where(df["Event"].isin(["OFF", "ON"]), 1, 0)
    df["_off_on"] = np.where(df["Event"].eq("OFF"), 0, np.where(df["Event"].eq("ON"), 1, 2))
    df = df.sort_values(["elapsedTime", "_chg", "_off_on"], kind="mergesort")

    skaters_on: dict[str, set[int]] = {t1: set(), t2: set()}
    goalies_on: dict[str, set[int]] = {t1: set(), t2: set()}

    toi: dict[tuple[str, str, int, str], float] = {}
    stats: dict[tuple[str, str, int, str], dict[str, float]] = {}
    current_home_score = 0.0
    current_away_score = 0.0

    def add_toi(start: int, end: int) -> None:
        if end <= start:
            return
        dt = float(end - start)
        for team in (t1, t2):
            score_diff = int(current_home_score - current_away_score) if team == t1 else int(current_away_score - current_home_score)
            score_state = _state_from_diff(score_diff)
            strength = _strength_for_team(team, t1, t2, skaters_on, goalies_on)
            key = (team, strength, score_diff, score_state)
            toi[key] = toi.get(key, 0.0) + dt

    def ensure_bucket(team: str, strength: str, score_diff: int, score_state: str) -> dict[str, float]:
        key = (team, strength, score_diff, score_state)
        if key not in stats:
            stats[key] = {}
        return stats[key]

    def add_metric(bucket: dict[str, float], field: str, value: float = 1.0) -> None:
        bucket[field] = bucket.get(field, 0.0) + value

    last_ts = 0
    for ts, grp in df.groupby("elapsedTime", sort=True):
        ts_int = int(pd.to_numeric(ts, errors="coerce"))
        add_toi(last_ts, ts_int)

        play_rows = grp.loc[~grp["Event"].isin(["OFF", "ON"])]
        for _, row in play_rows.iterrows():
            evt = str(row.get("Event", ""))
            team = row.get("eventTeam")
            if team not in (t1, t2):
                continue
            score_diff_value = pd.to_numeric(row.get("score_diff_for"), errors="coerce")
            score_diff = int(score_diff_value) if pd.notna(score_diff_value) else 0
            score_state_value = row.get("score_state")
            score_state = str(score_state_value) if pd.notna(score_state_value) and str(score_state_value) else _state_from_diff(score_diff)
            game_strength_value = row.get("gameStrength")
            raw_strength_value = row.get("strength")
            strength = (
                str(game_strength_value)
                if pd.notna(game_strength_value) and str(game_strength_value)
                else str(raw_strength_value)
                if pd.notna(raw_strength_value) and str(raw_strength_value)
                else _strength_for_team(str(team), t1, t2, skaters_on, goalies_on)
            )

            if evt in ("GOAL", "SHOT", "MISS", "BLOCK"):
                if evt == "BLOCK":
                    off_team = other[str(team)]
                    def_team = str(team)
                    off_diff = -score_diff
                    def_diff = score_diff
                    off_state = _state_from_diff(off_diff)
                    def_state = _state_from_diff(def_diff)
                    is_goal = False
                    is_shot = False
                    is_block = True
                    xg_eff = 0.0
                else:
                    off_team = str(team)
                    def_team = other[off_team]
                    off_diff = score_diff
                    def_diff = -score_diff
                    off_state = score_state
                    def_state = _state_from_diff(def_diff)
                    is_goal = evt == "GOAL"
                    is_shot = evt in ("GOAL", "SHOT")
                    is_block = False
                    xg_eff = float(pd.to_numeric(row.get(xg_col), errors="coerce")) if xg_col else 0.0
                    if pd.isna(xg_eff):
                        xg_eff = 0.0

                off_bucket = ensure_bucket(off_team, strength, off_diff, off_state)
                def_bucket = ensure_bucket(def_team, _strength_for_team(def_team, t1, t2, skaters_on, goalies_on), def_diff, def_state)

                add_metric(off_bucket, "CF")
                add_metric(def_bucket, "CA")
                if not is_block:
                    add_metric(off_bucket, "FF")
                    add_metric(def_bucket, "FA")
                if is_shot:
                    add_metric(off_bucket, "SF")
                    add_metric(def_bucket, "SA")
                if xg_eff:
                    add_metric(off_bucket, "xGF", xg_eff)
                    add_metric(def_bucket, "xGA", xg_eff)
                if is_goal:
                    add_metric(off_bucket, "GF")
                    add_metric(def_bucket, "GA")

            elif evt in ("PENL", "PEN", "PENALTY"):
                penalized_team = str(team)
                other_team = other[penalized_team]
                pen_diff = score_diff
                other_diff = -score_diff
                pen_state = score_state
                other_state = _state_from_diff(other_diff)
                pen_bucket = ensure_bucket(
                    penalized_team,
                    strength,
                    pen_diff,
                    pen_state,
                )
                other_bucket = ensure_bucket(
                    other_team,
                    _strength_for_team(other_team, t1, t2, skaters_on, goalies_on),
                    other_diff,
                    other_state,
                )
                add_metric(pen_bucket, "PA")
                add_metric(other_bucket, "PF")

        off_rows = grp.loc[grp["Event"].eq("OFF")]
        for _, row in off_rows.iterrows():
            team = row.get("eventTeam")
            pid = pd.to_numeric(row.get("player1Id"), errors="coerce")
            if team not in (t1, t2) or pd.isna(pid):
                continue
            if int(pd.to_numeric(row.get("isGoalie"), errors="coerce") or 0) == 1:
                goalies_on[str(team)].discard(int(pid))
            else:
                skaters_on[str(team)].discard(int(pid))

        on_rows = grp.loc[grp["Event"].eq("ON")]
        for _, row in on_rows.iterrows():
            team = row.get("eventTeam")
            pid = pd.to_numeric(row.get("player1Id"), errors="coerce")
            if team not in (t1, t2) or pd.isna(pid):
                continue
            if int(pd.to_numeric(row.get("isGoalie"), errors="coerce") or 0) == 1:
                goalies_on[str(team)].add(int(pid))
            else:
                skaters_on[str(team)].add(int(pid))

        if {"homeScore", "awayScore"}.issubset(grp.columns):
            current_home_score = float(pd.to_numeric(grp["homeScore"], errors="coerce").ffill().dropna().iloc[-1]) if pd.to_numeric(grp["homeScore"], errors="coerce").notna().any() else current_home_score
            current_away_score = float(pd.to_numeric(grp["awayScore"], errors="coerce").ffill().dropna().iloc[-1]) if pd.to_numeric(grp["awayScore"], errors="coerce").notna().any() else current_away_score

        last_ts = ts_int

    game_end = int(pd.to_numeric(df["elapsedTime"], errors="coerce").max())
    add_toi(last_ts, game_end)

    records: list[dict[str, object]] = []
    keys = set(toi) | set(stats)
    for team, strength, score_diff, score_state in sorted(keys):
        bucket = stats.get((team, strength, score_diff, score_state), {})
        seconds = float(toi.get((team, strength, score_diff, score_state), 0.0))
        records.append(
            {
                "team": team,
                "opp": other[team],
                "strength": strength,
                "score_diff": score_diff,
                "score_state": score_state,
                "seconds": seconds,
                "minutes": seconds / 60.0,
                "CF": bucket.get("CF", 0.0),
                "CA": bucket.get("CA", 0.0),
                "FF": bucket.get("FF", 0.0),
                "FA": bucket.get("FA", 0.0),
                "SF": bucket.get("SF", 0.0),
                "SA": bucket.get("SA", 0.0),
                "GF": bucket.get("GF", 0.0),
                "GA": bucket.get("GA", 0.0),
                "xGF": bucket.get("xGF", 0.0),
                "xGA": bucket.get("xGA", 0.0),
                "PF": bucket.get("PF", 0.0),
                "PA": bucket.get("PA", 0.0),
            }
        )

    return _normalize_analytics_table(pd.DataFrame(records), "team_strength_score_state_aggregates")


def build_score_adjusted_team_strength_aggregates(
    score_state_table: pd.DataFrame,
    *,
    weights: dict[str, dict[str, float]] | None = None,
) -> pd.DataFrame:
    """Build explicit score-adjusted team/strength aggregates from the raw split table.

    The default weights are deliberately transparent and conservative. They are
    intended as a baseline tied-state adjustment, not a claim to reproduce any
    external site's proprietary model.
    """
    if score_state_table.empty:
        return pd.DataFrame()

    adjusted = score_state_table.copy()
    weight_map = weights or DEFAULT_SCORE_ADJUSTMENT_WEIGHTS

    score_state = adjusted.get("score_state", pd.Series(index=adjusted.index, dtype="object")).fillna("tied").astype(str)
    adjusted["score_adjustment_for_weight"] = score_state.map(lambda s: weight_map.get(s, weight_map["tied"]).get("for", 1.0)).astype("Float64")
    adjusted["score_adjustment_against_weight"] = score_state.map(lambda s: weight_map.get(s, weight_map["tied"]).get("against", 1.0)).astype("Float64")

    for_fields = ("CF", "FF", "SF", "GF", "xGF", "PF")
    against_fields = ("CA", "FA", "SA", "GA", "xGA", "PA")
    for field in for_fields:
        if field in adjusted.columns:
            adjusted[field] = (
                pd.to_numeric(adjusted[field], errors="coerce").fillna(0)
                * pd.to_numeric(adjusted["score_adjustment_for_weight"], errors="coerce").fillna(1.0)
            ).astype("Float64")
    for field in against_fields:
        if field in adjusted.columns:
            adjusted[field] = (
                pd.to_numeric(adjusted[field], errors="coerce").fillna(0)
                * pd.to_numeric(adjusted["score_adjustment_against_weight"], errors="coerce").fillna(1.0)
            ).astype("Float64")

    agg_spec: dict[str, str] = {"seconds": "sum", "minutes": "sum"}
    for field in ("CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA"):
        if field in adjusted.columns:
            agg_spec[field] = "sum"

    out = adjusted.groupby(["team", "opp", "strength"], dropna=False, as_index=False).agg(agg_spec)
    if "seconds" in out.columns:
        denom = pd.to_numeric(out["seconds"], errors="coerce").replace(0, np.nan) / 3600.0
        for field in ("CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA"):
            if field in out.columns:
                out[f"{field}_per60"] = (pd.to_numeric(out[field], errors="coerce") / denom).fillna(0).astype("Float64")

    return _normalize_analytics_table(out, "score_adjusted_team_strength_aggregates")


def build_nhl_pbp_analytics_tables(
    pbp_df: pd.DataFrame,
    *,
    focus_team: str | None = None,
    combo_n_team: int = 2,
    combo_m_opp: int = 0,
    combo_min_toi: int = 15,
    include_goalies: bool = False,
    rates: bool = False,
) -> PBPAnalyticsTables:
    """Build the legacy NHL analytics tables from one `game_pbp()` DataFrame."""
    from .nhl.legacy_metrics import (
        combo_on_ice_stats,
        combo_on_ice_stats_both_teams,
        on_ice_stats_by_player_strength,
        team_strength_aggregates,
        toi_by_player_and_score_state,
        toi_by_player_and_strength,
        toi_by_strength,
    )

    if pbp_df.empty:
        empty = pd.DataFrame()
        return PBPAnalyticsTables(
            toi_by_strength=empty.copy(),
            toi_by_player_and_strength=empty.copy(),
            toi_by_player_and_score_state=empty.copy(),
            on_ice_stats_by_player_strength=empty.copy(),
            combo_on_ice_stats=empty.copy(),
            combo_on_ice_stats_both_teams=empty.copy(),
            team_strength_aggregates=empty.copy(),
            team_strength_score_state_aggregates=empty.copy(),
            score_adjusted_team_strength_aggregates=empty.copy(),
        )

    pbp = _ensure_legacy_event_aliases(pbp_df.copy())
    if focus_team is None:
        home_candidates = pbp.get("home_team")
        if home_candidates is not None:
            non_null_home = home_candidates.dropna()
            focus_team = str(non_null_home.iloc[0]) if not non_null_home.empty else None
    if focus_team is None:
        teams = pbp.get("event_team", pd.Series(dtype="object")).dropna().astype(str).unique().tolist()
        if len(teams) != 2:
            raise ValueError("Could not infer focus_team from pbp; pass focus_team explicitly")
        focus_team = sorted(teams)[0]
    game_id = pbp["game_id"].dropna().iloc[0] if "game_id" in pbp.columns and pbp["game_id"].notna().any() else None

    raw_team_strength = _apply_column_style(
        _attach_game_id(
            _normalize_analytics_table(
                team_strength_aggregates(
                    pbp,
                    include_goalies=include_goalies,
                    rates=rates,
                ),
                "team_strength_aggregates",
            ),
            game_id,
        ),
        "snake_case",
    )
    team_strength_score_state = _apply_column_style(
        _attach_game_id(
            build_team_strength_score_state_aggregates(pbp),
            game_id,
        ),
        "snake_case",
    )
    score_adjusted_team_strength = _apply_column_style(
        _attach_game_id(
            build_score_adjusted_team_strength_aggregates(team_strength_score_state),
            game_id,
        ),
        "snake_case",
    )

    return PBPAnalyticsTables(
        toi_by_strength=_apply_column_style(
            _attach_game_id(_normalize_analytics_table(toi_by_strength(pbp), "toi_by_strength"), game_id),
            "snake_case",
        ),
        toi_by_player_and_strength=_apply_column_style(
            _attach_game_id(
                _normalize_analytics_table(toi_by_player_and_strength(pbp), "toi_by_player_and_strength"),
                game_id,
            ),
            "snake_case",
        ),
        toi_by_player_and_score_state=_apply_column_style(
            _attach_game_id(
                _normalize_analytics_table(
                    _normalize_toi_player_score_state(toi_by_player_and_score_state(pbp)),
                    "toi_by_player_and_score_state",
                ),
                game_id,
            ),
            "snake_case",
        ),
        on_ice_stats_by_player_strength=_apply_column_style(
            _attach_game_id(
                _normalize_analytics_table(
                    on_ice_stats_by_player_strength(
                        pbp,
                        include_goalies=include_goalies,
                        rates=rates,
                    ),
                    "on_ice_stats_by_player_strength",
                ),
                game_id,
            ),
            "snake_case",
        ),
        combo_on_ice_stats=_apply_column_style(
            _attach_game_id(
                _normalize_analytics_table(
                    combo_on_ice_stats(
                        pbp,
                        focus_team=str(focus_team),
                        n_team=combo_n_team,
                        m_opp=combo_m_opp,
                        min_TOI=combo_min_toi,
                        include_goalies=include_goalies,
                        rates=rates,
                    ),
                    "combo_on_ice_stats",
                ),
                game_id,
            ),
            "snake_case",
        ),
        combo_on_ice_stats_both_teams=_apply_column_style(
            _attach_game_id(
                _normalize_analytics_table(
                    combo_on_ice_stats_both_teams(
                        pbp,
                        n_team=combo_n_team,
                        m_opp=combo_m_opp,
                        min_TOI=combo_min_toi,
                        include_goalies=include_goalies,
                        rates=rates,
                    ),
                    "combo_on_ice_stats_both_teams",
                ),
                game_id,
            ),
            "snake_case",
        ),
        team_strength_aggregates=raw_team_strength,
        team_strength_score_state_aggregates=team_strength_score_state,
        score_adjusted_team_strength_aggregates=score_adjusted_team_strength,
    )


def build_historical_nhl_pbp_analytics_tables(
    tables_by_game: list[PBPAnalyticsTables],
) -> HistoricalPBPAnalyticsTables:
    """Aggregate many single-game NHL analytics table bundles."""
    if not tables_by_game:
        empty = pd.DataFrame()
        return HistoricalPBPAnalyticsTables(
            toi_by_strength=empty.copy(),
            toi_by_player_and_strength=empty.copy(),
            toi_by_player_and_score_state=empty.copy(),
            on_ice_stats_by_player_strength=empty.copy(),
            combo_on_ice_stats=empty.copy(),
            combo_on_ice_stats_both_teams=empty.copy(),
            team_strength_aggregates=empty.copy(),
            team_strength_score_state_aggregates=empty.copy(),
            score_adjusted_team_strength_aggregates=empty.copy(),
        )

    aggregated_team_strength_score_state = _normalize_analytics_table(
        _aggregate_analytics_table(
            [t.team_strength_score_state_aggregates for t in tables_by_game],
            ["team", "opp", "strength", "score_diff", "score_state"],
        ),
        "team_strength_score_state_aggregates",
    )

    return HistoricalPBPAnalyticsTables(
        toi_by_strength=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.toi_by_strength for t in tables_by_game],
                ["strength"],
            ),
            "toi_by_strength",
        ),
        toi_by_player_and_strength=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.toi_by_player_and_strength for t in tables_by_game],
                ["player1_id", "player1_name", "event_team", "strength"],
            ),
            "toi_by_player_and_strength",
        ),
        toi_by_player_and_score_state=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.toi_by_player_and_score_state for t in tables_by_game],
                ["player1_id", "player1_name", "event_team", "score_diff", "score_state"],
            ),
            "toi_by_player_and_score_state",
        ),
        on_ice_stats_by_player_strength=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.on_ice_stats_by_player_strength for t in tables_by_game],
                ["player1_id", "player1_name", "event_team", "strength"],
            ),
            "on_ice_stats_by_player_strength",
        ),
        combo_on_ice_stats=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.combo_on_ice_stats for t in tables_by_game],
                ["team", "opp", "team_combo", "opp_combo", "team_combo_pos", "opp_combo_pos", "strength"],
            ),
            "combo_on_ice_stats",
        ),
        combo_on_ice_stats_both_teams=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.combo_on_ice_stats_both_teams for t in tables_by_game],
                ["team", "opp", "team_combo", "opp_combo", "team_combo_pos", "opp_combo_pos", "strength"],
            ),
            "combo_on_ice_stats_both_teams",
        ),
        team_strength_aggregates=_normalize_analytics_table(
            _aggregate_analytics_table(
                [t.team_strength_aggregates for t in tables_by_game],
                ["team", "opp", "strength"],
            ),
            "team_strength_aggregates",
        ),
        team_strength_score_state_aggregates=aggregated_team_strength_score_state,
        score_adjusted_team_strength_aggregates=_normalize_analytics_table(
            build_score_adjusted_team_strength_aggregates(aggregated_team_strength_score_state),
            "score_adjusted_team_strength_aggregates",
        ),
    )


def build_replay_feature_frame(tracking_df: pd.DataFrame) -> pd.DataFrame:
    """Build a frame-level replay feature table for modeling workflows."""
    if tracking_df.empty:
        return tracking_df.copy()

    required = {"entity_id", "time_stamp", "rink_x", "rink_y"}
    missing = required.difference(tracking_df.columns)
    if missing:
        raise ValueError(f"tracking_df is missing required columns: {sorted(missing)}")

    df = tracking_df.copy()
    df["time_stamp"] = pd.to_numeric(df["time_stamp"], errors="coerce")
    goal_time = df["time_stamp"].max()
    df["time_to_goal"] = goal_time - df["time_stamp"]

    if {"event_xcoord", "event_ycoord"}.issubset(df.columns):
        event_x = pd.to_numeric(df["event_xcoord"], errors="coerce")
        event_y = pd.to_numeric(df["event_ycoord"], errors="coerce")
        df["distance_to_event"] = np.hypot(
            pd.to_numeric(df["rink_x"], errors="coerce") - event_x,
            pd.to_numeric(df["rink_y"], errors="coerce") - event_y,
        )

    for role_col, out_col in (
        ("scoring_player_id", "is_scorer"),
        ("shooting_player_id", "is_shooter"),
        ("assist1_player_id", "is_assist1"),
        ("assist2_player_id", "is_assist2"),
    ):
        if {"player_id", role_col}.issubset(df.columns):
            df[out_col] = pd.to_numeric(df["player_id"], errors="coerce").eq(
                pd.to_numeric(df[role_col], errors="coerce")
            ).fillna(False).astype(int)

    if {"team_id", "event_team_id"}.issubset(df.columns):
        df["is_event_team"] = pd.to_numeric(df["team_id"], errors="coerce").eq(
            pd.to_numeric(df["event_team_id"], errors="coerce")
        ).fillna(False).astype(int)

    return normalize_table(df, "replay_features")


def build_event_feature_frame(pbp_df: pd.DataFrame) -> pd.DataFrame:
    """Build event-level features from play-by-play data."""
    if pbp_df.empty:
        return pbp_df.copy()

    df = _separate_shift_duration(pbp_df.copy())
    if {"time_remaining", "period"}.issubset(df.columns):
        seconds_remaining = df["time_remaining"].map(_time_to_seconds)
        df["seconds_remaining_in_period"] = pd.to_numeric(seconds_remaining, errors="coerce")
        df["seconds_elapsed_in_game"] = (pd.to_numeric(df.get("period"), errors="coerce") - 1) * 1200 + (
            1200 - df["seconds_remaining_in_period"]
        )

    if {"home_score", "away_score", "event_team", "home_team", "away_team"}.issubset(df.columns):
        is_home_event = df["event_team"].eq(df["home_team"])
        df["is_home_event"] = is_home_event.astype(int)
        df["score_diff_for"] = np.where(
            is_home_event,
            pd.to_numeric(df["home_score"], errors="coerce") - pd.to_numeric(df["away_score"], errors="coerce"),
            pd.to_numeric(df["away_score"], errors="coerce") - pd.to_numeric(df["home_score"], errors="coerce"),
        )
        df["score_diff_against"] = -df["score_diff_for"]

    if {"event_type", "event_zone"}.issubset(df.columns):
        df["is_offensive_zone_event"] = df["event_zone"].eq("O").astype("Int8")

    return normalize_table(df, "event_features")


def build_score_state_feature_frame(pbp_df: pd.DataFrame) -> pd.DataFrame:
    """Build score/clock-context features aligned to play-by-play rows."""
    if pbp_df.empty:
        return pbp_df.copy()

    df = pbp_df.copy()
    home = pd.to_numeric(df["home_score"] if "home_score" in df.columns else pd.Series(pd.NA, index=df.index), errors="coerce")
    away = pd.to_numeric(df["away_score"] if "away_score" in df.columns else pd.Series(pd.NA, index=df.index), errors="coerce")
    event_team = df.get("event_team", pd.Series(index=df.index, dtype="object")).fillna("").astype(str)
    home_team = df.get("home_team", pd.Series(index=df.index, dtype="object")).fillna("").astype(str)
    away_team = df.get("away_team", pd.Series(index=df.index, dtype="object")).fillna("").astype(str)
    is_home_event = event_team.eq(home_team)
    is_away_event = event_team.eq(away_team)

    score_for = home.where(is_home_event, away.where(is_away_event))
    score_against = away.where(is_home_event, home.where(is_away_event))
    score_diff = score_for - score_against

    out = pd.DataFrame(
        {
            "game_id": df.get("game_id"),
            "event_id": df.get("event_id"),
            "score_for": score_for.astype("Float64"),
            "score_against": score_against.astype("Float64"),
            "score_diff_for": score_diff.astype("Float64"),
            "is_tied": score_diff.fillna(0).eq(0).astype("Int8"),
            "is_leading": score_diff.gt(0).fillna(False).astype("Int8"),
            "is_trailing": score_diff.lt(0).fillna(False).astype("Int8"),
        }
    )
    if "game_seconds" in df.columns:
        out["game_seconds"] = pd.to_numeric(df["game_seconds"], errors="coerce").astype("Float64")
        out["seconds_remaining_in_game"] = (3600 - out["game_seconds"]).clip(lower=0).astype("Float64")
    return out


def build_replay_context_feature_frame(bundles: list[GameBundle]) -> pd.DataFrame:
    """Build event-level replay context features from replay tracking tables."""
    replay = build_historical_table(bundles, table="replay_tracking", engine="pandas")
    assert isinstance(replay, pd.DataFrame)
    if replay.empty:
        return pd.DataFrame(columns=["game_id", "event_id", "replay_entity_count", "replay_home_entity_count"])

    grouped = replay.groupby(["game_id", "event_id"], dropna=False)
    out = grouped.agg(
        replay_entity_count=("entity_id", "nunique"),
        replay_home_entity_count=("is_home_team", lambda s: pd.to_numeric(s, errors="coerce").fillna(0).eq(1).sum()),
        replay_max_timestamp=("time_stamp", lambda s: pd.to_numeric(s, errors="coerce").max()),
    ).reset_index()
    for col in ("replay_entity_count", "replay_home_entity_count"):
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0).astype("Int64")
    out["replay_max_timestamp"] = pd.to_numeric(out["replay_max_timestamp"], errors="coerce").astype("Float64")
    return out


def build_historical_feature_frame(
    bundles: list[GameBundle],
    include_replay: bool = False,
    engine: str = "pandas",
) -> pd.DataFrame | pl.DataFrame | pl.LazyFrame:
    """Build a historical feature table across many bundles."""
    pbp = build_historical_table(bundles, table="pbp", engine="pandas")
    assert isinstance(pbp, pd.DataFrame)
    event_features = build_event_feature_frame(pbp)
    score_state = build_score_state_feature_frame(pbp)
    if not score_state.empty:
        extra_columns = [col for col in score_state.columns if col not in event_features.columns]
        event_features = pd.concat(
            [event_features.reset_index(drop=True), score_state[extra_columns].reset_index(drop=True)], axis=1,
        )

    if include_replay:
        replay = build_historical_table(bundles, table="replay_features", engine="pandas")
        assert isinstance(replay, pd.DataFrame)
        if not replay.empty and {"game_id", "event_id"}.issubset(replay.columns):
            replay_counts = replay.dropna(subset=["game_id", "event_id"]).groupby(
                ["game_id", "event_id"]
            ).size().rename("replay_row_count").reset_index()
            event_features = event_features.merge(
                replay_counts, on=["game_id", "event_id"], how="left", validate="many_to_one",
            )
            event_features["replay_row_count"] = event_features["replay_row_count"].fillna(0).astype("Int64")
        replay_context = build_replay_context_feature_frame(bundles)
        if not replay_context.empty:
            event_features = event_features.merge(
                replay_context.dropna(subset=["game_id", "event_id"]),
                on=["game_id", "event_id"], how="left", validate="many_to_one",
            )

    if engine == "pandas":
        return event_features
    if engine in ("polars", "polars_lazy"):
        pl_frame = pl.from_pandas(_coerce_object_cols_for_polars(event_features))
        return pl_frame if engine == "polars" else pl_frame.lazy()
    raise ValueError("engine must be 'pandas', 'polars', or 'polars_lazy'")


@dataclass(slots=True)
class TrainingDataset:
    """Container for training-ready features, targets, and manifest metadata."""

    features: pd.DataFrame | pl.DataFrame | pl.LazyFrame
    target: pd.Series | pl.Series
    manifest: DatasetManifest | dict[str, object]

    @property
    def targets(self) -> pd.Series | pl.Series:
        """Backward-compatible alias for the single target vector."""
        return self.target

    def to_parquet(self, directory: str | Path) -> Path:
        """Persist a training dataset artifact for notebook and batch workflows."""
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)

        features = self.features.collect() if isinstance(self.features, pl.LazyFrame) else self.features
        if isinstance(features, pl.DataFrame):
            features_df = features.to_pandas()
        else:
            features_df = features.copy()

        target = self.target
        if isinstance(target, pl.Series):
            target_series = pd.Series(target.to_list(), name=target.name)
        else:
            target_series = target.copy()
        manifest_payload = self.manifest.to_dict() if isinstance(self.manifest, DatasetManifest) else dict(self.manifest)
        metadata = manifest_payload.get("metadata")
        metadata_dict = metadata if isinstance(metadata, dict) else {}
        target_name = target_series.name or str(metadata_dict.get("target_name", "target"))
        target_df = pd.DataFrame({target_name: target_series})

        pl.from_pandas(_coerce_object_cols_for_polars(features_df), nan_to_null=True).write_parquet(out_dir / "features.parquet")
        pl.from_pandas(_coerce_object_cols_for_polars(target_df), nan_to_null=True).write_parquet(out_dir / "target.parquet")
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return out_dir

    @classmethod
    def from_parquet(cls, directory: str | Path) -> TrainingDataset:
        """Load a persisted training dataset artifact as pandas-backed objects."""
        in_dir = Path(directory)
        manifest_payload = json.loads((in_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest = DatasetManifest(
            manifest_version=str(manifest_payload["manifest_version"]),
            league=str(manifest_payload["league"]),
            artifact_type=str(manifest_payload["artifact_type"]),
            schema_versions=dict(manifest_payload.get("schema_versions", {})),
            bundle_count=int(manifest_payload.get("bundle_count", 0)),
            game_ids=list(manifest_payload.get("game_ids", [])),
            feature_sets=list(manifest_payload.get("feature_sets", [])),
            target=manifest_payload.get("target"),
            engine=str(manifest_payload.get("engine", "pandas")),
            metadata=dict(manifest_payload.get("metadata", {})),
        )
        features = pl.read_parquet(in_dir / "features.parquet").to_pandas()
        target_df = pl.read_parquet(in_dir / "target.parquet").to_pandas()
        target_name = target_df.columns[0] if not target_df.empty else str(
            manifest.get("metadata", {}).get("target_name", "target")
        )
        target = target_df[target_name] if target_name in target_df.columns else pd.Series(name=target_name, dtype="Int8")
        return cls(features=features, target=target, manifest=manifest)


def _target_is_goal_event(features: pd.DataFrame) -> pd.Series:
    if "event_type" not in features.columns:
        return pd.Series(dtype="Int8")
    return features["event_type"].eq("goal").astype("Int8")


def _target_is_home_event(features: pd.DataFrame) -> pd.Series:
    if "is_home_event" not in features.columns:
        return pd.Series(dtype="Int8")
    return pd.to_numeric(features["is_home_event"], errors="coerce").fillna(0).astype("Int8")


def _target_is_scoring_chance(features: pd.DataFrame) -> pd.Series:
    event_type = features.get("event_type", pd.Series(dtype="object"))
    score_diff = pd.to_numeric(features.get("score_diff_for"), errors="coerce")
    return event_type.isin(["goal", "shot-on-goal"]).where(score_diff.notna(), False).astype("Int8")


def _target_is_trailing_event(features: pd.DataFrame) -> pd.Series:
    trailing = pd.to_numeric(features.get("is_trailing"), errors="coerce")
    return trailing.fillna(0).astype("Int8")


def _target_is_rebound_attempt(features: pd.DataFrame) -> pd.Series:
    event_type = features.get("event_type", pd.Series(dtype="object")).fillna("")
    prev_event = features.get("previous_event", pd.Series(dtype="object")).fillna("")
    return (event_type.isin(["goal", "shot-on-goal", "missed-shot"]) & prev_event.isin(["SHOT", "GOAL"])).astype("Int8")


def _target_next_event_is_goal(features: pd.DataFrame) -> pd.Series:
    event_type = features.get("event_type", pd.Series(dtype="object")).fillna("")
    game_ids = features.get("game_id", pd.Series(range(len(features))))
    next_event = event_type.groupby(game_ids, dropna=False).shift(-1).fillna("")
    return next_event.eq("goal").astype("Int8")


def _target_is_rush_attempt(features: pd.DataFrame) -> pd.Series:
    event_type = features.get("event_type", pd.Series(dtype="object")).fillna("")
    seconds_elapsed = pd.to_numeric(features.get("seconds_elapsed_in_game"), errors="coerce")
    game_ids = features.get("game_id", pd.Series(range(len(features))))
    prev_event = event_type.groupby(game_ids, dropna=False).shift(1).fillna("")
    prev_seconds = seconds_elapsed.groupby(game_ids, dropna=False).shift(1)
    time_gap = seconds_elapsed - prev_seconds
    return (
        event_type.isin(["goal", "shot-on-goal", "missed-shot"])
        & prev_event.isin(["TAKE", "BLOCK", "FAC", "GIVE"])
        & time_gap.le(8)
    ).fillna(False).astype("Int8")


def _target_score_state_change(features: pd.DataFrame) -> pd.Series:
    home_score = pd.to_numeric(features.get("home_score"), errors="coerce")
    away_score = pd.to_numeric(features.get("away_score"), errors="coerce")
    game_ids = features.get("game_id", pd.Series(range(len(features))))
    next_home = home_score.groupby(game_ids, dropna=False).shift(-1)
    next_away = away_score.groupby(game_ids, dropna=False).shift(-1)
    return (
        next_home.notna()
        & next_away.notna()
        & (next_home.ne(home_score) | next_away.ne(away_score))
    ).fillna(False).astype("Int8")


FEATURE_REGISTRY: dict[str, dict[str, Any]] = {
    "event": {
        "spec": FeatureSetSpec(
            name="event",
            version="1",
            required_tables=("pbp",),
            output_schema="event_features@1",
            description="Event-level derived time, score, and game-state features.",
        ),
        "builder": build_event_feature_frame,
    },
    "historical": {
        "spec": FeatureSetSpec(
            name="historical",
            version="1",
            required_tables=("pbp",),
            output_schema="event_features@1",
            description="Historical event-level dataset assembled across many bundles.",
        ),
        "builder": build_historical_feature_frame,
    },
    "score_state": {
        "spec": FeatureSetSpec(
            name="score_state",
            version="1",
            required_tables=("pbp",),
            output_schema="score_state_features@1",
            description="Event-level score-state and clock-context features.",
        ),
        "builder": build_score_state_feature_frame,
    },
    "replay": {
        "spec": FeatureSetSpec(
            name="replay",
            version="1",
            required_tables=("replay_tracking",),
            output_schema="replay_features@1",
            description="Tracking-frame replay features for goal-replay modeling workflows.",
        ),
        "builder": build_replay_feature_frame,
    },
}

FEATURE_SET_ALIASES: dict[str, str] = {
    "event_features": "event",
    "historical_features": "historical",
    "score_state_features": "score_state",
    "replay_features": "replay",
}

TARGET_BUILDERS: dict[str, dict[str, Any]] = {
    "is_goal_event": {
        "spec": TargetSpec(
            name="is_goal_event",
            version="1",
            required_columns=("event_type",),
            description="Whether the play record is a goal event.",
        ),
        "builder": _target_is_goal_event,
    },
    "is_home_event": {
        "spec": TargetSpec(
            name="is_home_event",
            version="1",
            required_columns=("is_home_event",),
            description="Whether the event belongs to the home team.",
        ),
        "builder": _target_is_home_event,
    },
    "is_scoring_chance": {
        "spec": TargetSpec(
            name="is_scoring_chance",
            version="1",
            required_columns=("event_type",),
            description="Simple event-level scoring-chance proxy for baseline modeling.",
        ),
        "builder": _target_is_scoring_chance,
    },
    "is_trailing_event": {
        "spec": TargetSpec(
            name="is_trailing_event",
            version="1",
            required_columns=("is_trailing",),
            description="Whether the event team's score state is trailing at that event.",
        ),
        "builder": _target_is_trailing_event,
    },
    "is_rebound_attempt": {
        "spec": TargetSpec(
            name="is_rebound_attempt",
            version="1",
            required_columns=("event_type",),
            description="Baseline rebound proxy using current and previous event labels.",
        ),
        "builder": _target_is_rebound_attempt,
    },
    "next_event_is_goal": {
        "spec": TargetSpec(
            name="next_event_is_goal",
            version="1",
            required_columns=("event_type", "game_id"),
            description="Whether the next event in the same game is a goal.",
        ),
        "builder": _target_next_event_is_goal,
    },
    "is_rush_attempt": {
        "spec": TargetSpec(
            name="is_rush_attempt",
            version="1",
            required_columns=("event_type", "seconds_elapsed_in_game", "game_id"),
            description="Heuristic rush-shot label using preceding event type and short transition time.",
        ),
        "builder": _target_is_rush_attempt,
    },
    "score_state_change": {
        "spec": TargetSpec(
            name="score_state_change",
            version="1",
            required_columns=("home_score", "away_score", "game_id"),
            description="Whether the next event changes the actual scoreboard state in the same game.",
        ),
        "builder": _target_score_state_change,
    },
}


def list_feature_sets() -> list[FeatureSetSpec]:
    """Return registered feature-set specs for notebook and marimo discovery."""
    return [entry["spec"] for entry in FEATURE_REGISTRY.values()]


def list_targets() -> list[TargetSpec]:
    """Return registered target specs for notebook and marimo discovery."""
    return [entry["spec"] for entry in TARGET_BUILDERS.values()]


def benchmark_feature_engines(
    bundles: list[GameBundle],
    *,
    include_replay: bool = False,
    repetitions: int = 3,
) -> pd.DataFrame:
    """Benchmark the public historical feature-frame build across engines."""
    base = benchmark_historical_engines(bundles, table="pbp", repetitions=repetitions)
    rows: list[dict[str, object]] = []
    for engine in ("pandas", "polars", "polars_lazy"):
        timings: list[float] = []
        for _ in range(max(repetitions, 1)):
            start = pd.Timestamp.utcnow()
            result = build_historical_feature_frame(bundles, include_replay=include_replay, engine=engine)
            if isinstance(result, pl.LazyFrame):
                result.collect()
            timings.append((pd.Timestamp.utcnow() - start).total_seconds())
        rows.append(
            {
                "table": "historical_features",
                "engine": engine,
                "mean_seconds": round(sum(timings) / len(timings), 6),
                "min_seconds": round(min(timings), 6),
                "max_seconds": round(max(timings), 6),
            }
        )
    return pd.concat([base, pd.DataFrame(rows)], ignore_index=True)


def build_training_dataset(
    bundles: list[GameBundle],
    feature_sets: list[str] | None = None,
    target: str = "is_goal_event",
    include_replay: bool = False,
    engine: str = "pandas",
    manifest_version: str = "1",
) -> TrainingDataset:
    """Build a training dataset with manifest and registered target builder."""
    requested_features = [
        FEATURE_SET_ALIASES.get(name, name)
        for name in (feature_sets or ["event"])
    ]
    unsupported = [name for name in requested_features if name not in FEATURE_REGISTRY]
    if unsupported:
        raise ValueError(f"Unknown feature set(s): {unsupported}")
    if target not in TARGET_BUILDERS:
        raise ValueError(f"Unknown target builder: {target}")

    pbp = build_historical_table(bundles, table="pbp", engine="pandas")
    assert isinstance(pbp, pd.DataFrame)

    feature_frames: list[tuple[str, pd.DataFrame]] = []
    for name in requested_features:
        if name == "event":
            feature_frames.append((name, build_event_feature_frame(pbp)))
        elif name == "historical":
            frame = build_historical_feature_frame(bundles, include_replay=include_replay, engine="pandas")
            assert isinstance(frame, pd.DataFrame)
            feature_frames.append((name, frame))
        elif name == "score_state":
            feature_frames.append((name, build_score_state_feature_frame(pbp)))
        elif name == "replay":
            feature_frames.append((name, build_replay_context_feature_frame(bundles)))
        else:
            raise ValueError(f"Unknown feature set: {name}")

    row_frames = [frame for name, frame in feature_frames if name != "replay"]
    replay_frames = [frame for name, frame in feature_frames if name == "replay"]
    features_df = row_frames[0].reset_index(drop=True) if row_frames else replay_frames.pop(0)
    for frame in row_frames[1:]:
        if len(frame) != len(features_df):
            raise ValueError("PBP-derived feature sets must have the same number of rows")
        extra_columns = [col for col in frame.columns if col not in features_df.columns]
        features_df = pd.concat([features_df, frame[extra_columns].reset_index(drop=True)], axis=1)
    for frame in replay_frames:
        merge_keys = ["game_id", "event_id"]
        if not all(key in features_df.columns and key in frame.columns for key in merge_keys):
            raise ValueError("Replay features require game_id and event_id columns")
        merge_cols = merge_keys + [col for col in frame.columns if col not in features_df.columns]
        features_df = features_df.merge(
            frame[merge_cols].dropna(subset=merge_keys), on=merge_keys, how="left", validate="many_to_one",
        )

    features_df = normalize_table(features_df, "training_features")
    target_spec = TARGET_BUILDERS[target]["spec"]
    missing_required = [
        column for column in target_spec.required_columns
        if column not in features_df.columns
    ]
    if missing_required:
        raise ValueError(
            f"Target builder '{target}' is missing required feature columns: {missing_required}"
        )

    target_series = TARGET_BUILDERS[target]["builder"](features_df)
    feature_specs = [FEATURE_REGISTRY[name]["spec"].to_dict() for name in requested_features]
    target_spec_dict = target_spec.to_dict()
    manifest = build_dataset_manifest(
        bundles,
        artifact_type="training_dataset",
        feature_sets=feature_specs,
        target=target_spec_dict,
        engine=engine,
        metadata={
            "include_replay": include_replay,
            "manifest_version": manifest_version,
            "feature_set_names": requested_features,
            "target_name": target,
            "row_count": int(len(features_df)),
        },
    )

    if engine == "pandas":
        return TrainingDataset(features=features_df, target=target_series, manifest=manifest)
    if engine == "polars":
        return TrainingDataset(
            features=pl.from_pandas(features_df),
            target=pl.Series(name=target, values=target_series.to_list()),
            manifest=manifest,
        )
    if engine == "polars_lazy":
        return TrainingDataset(
            features=pl.from_pandas(features_df).lazy(),
            target=pl.Series(name=target, values=target_series.to_list()),
            manifest=manifest,
        )
    raise ValueError("engine must be 'pandas', 'polars', or 'polars_lazy'")
