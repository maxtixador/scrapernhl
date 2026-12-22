"""Formal schema and manifest contracts for dataset and ML artifacts."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

LOG = logging.getLogger(__name__)

_PRESERVE_CASE_COLUMNS = frozenset({
    "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA",
    "xGF", "xGA", "PF", "PA",
    "CF%", "FF%", "SF%", "GF%", "xGF%",
    "CF_per60", "CA_per60", "FF_per60", "FA_per60",
    "SF_per60", "SA_per60", "GF_per60", "GA_per60",
    "xGF_per60", "xGA_per60", "PF_per60", "PA_per60",
})


def _to_snake_case(name: str) -> str:
    if name in _PRESERVE_CASE_COLUMNS:
        return name
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    text = re.sub(r"[^0-9A-Za-z]+", "_", text)
    return text.strip("_").lower()


def _to_lower_camel(name: str) -> str:
    if "_" not in name:
        return name
    head, *tail = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in tail if part)


def _column_candidates(column: str) -> tuple[str, ...]:
    """Return common schema aliases for a logical column name."""
    aliases = [
        column,
        _to_snake_case(column),
        _to_lower_camel(column),
    ]
    special = {
        "time_stamp": ("timeStamp",),
        "full_name": ("fullName",),
        "first_name": ("firstName",),
        "last_name": ("lastName",),
        "position_code": ("positionCode",),
        "sweater_number": ("sweaterNumber",),
    }
    aliases.extend(special.get(column, ()))
    return tuple(dict.fromkeys(alias for alias in aliases if alias))


def _matching_columns(df: pd.DataFrame, column: str) -> list[str]:
    candidates = set(_column_candidates(column))
    return [candidate for candidate in df.columns if candidate in candidates]


@dataclass(frozen=True, slots=True)
class TableSchema:
    """Schema contract for one named table artifact."""

    name: str
    version: str
    required_columns: tuple[str, ...] = ()
    optional_columns: tuple[str, ...] = ()
    dtypes: dict[str, str] = field(default_factory=dict)
    column_order: tuple[str, ...] = ()

    def normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        """Normalize dtypes and column order for a table."""
        out = df.copy()
        for column, dtype in self.dtypes.items():
            for actual_column in _matching_columns(out, column):
                try:
                    if dtype.startswith(("Int", "Float")):
                        values = out[actual_column]
                        numeric = pd.to_numeric(values, errors="coerce")
                        if (values.notna() & numeric.isna()).any():
                            LOG.warning(
                                "%s.%s contains invalid numeric values; preserving the original column",
                                self.name, actual_column,
                            )
                            continue
                        out[actual_column] = numeric.astype(dtype)
                    else:
                        out[actual_column] = out[actual_column].astype(dtype)
                except (TypeError, ValueError) as exc:
                    LOG.warning(
                        "%s.%s could not be normalized to %s; preserving the original column: %s",
                        self.name, actual_column, dtype, exc,
                    )
                    continue

        ordered = []
        seen = set()
        for column in self.column_order:
            for candidate in _column_candidates(column):
                if candidate in out.columns and candidate not in seen:
                    ordered.append(candidate)
                    seen.add(candidate)
                    break
        rest = [column for column in out.columns if column not in ordered]
        return out[ordered + rest]

    def validate(self, df: pd.DataFrame, *, strict: bool = False) -> None:
        """Validate required columns and, optionally, core data quality."""
        missing = [
            column
            for column in self.required_columns
            if not any(candidate in df.columns for candidate in _column_candidates(column))
        ]
        if missing:
            raise ValueError(f"{self.name} is missing required columns: {missing}")
        if strict:
            self._validate_quality(df)

    def _validate_quality(self, df: pd.DataFrame) -> None:
        if df.empty:
            raise ValueError(f"{self.name} must not be empty in strict mode")
        pregame = pd.Series(False, index=df.index)
        if self.name in {"pbp", "game_pbp"}:
            event_columns = _matching_columns(df, "event_type")
            if event_columns:
                pregame = df[event_columns[0]].isin({"pregame-start", "pregame-end", "anthem"})
        for column in self.required_columns:
            actual = _matching_columns(df, column)[0]
            missing = df[actual].isna()
            if column == "period":
                missing &= ~pregame
            if missing.any():
                raise ValueError(f"{self.name}.{actual} contains missing required values")
            if df[actual].map(lambda value: isinstance(value, str) and not value.strip()).any():
                raise ValueError(f"{self.name}.{actual} contains empty required values")
        for column, dtype in self.dtypes.items():
            if not dtype.startswith(("Int", "Float")):
                continue
            for actual in _matching_columns(df, column):
                values = df[actual]
                numeric = pd.to_numeric(values, errors="coerce")
                if (values.notna() & numeric.isna()).any():
                    raise ValueError(f"{self.name}.{actual} contains invalid numeric values")
                if not np.isfinite(numeric.dropna().astype(float)).all():
                    raise ValueError(f"{self.name}.{actual} contains non-finite values")
                if dtype.startswith("Int") and (numeric.dropna() % 1 != 0).any():
                    raise ValueError(f"{self.name}.{actual} contains non-integer values")

        for column in ("game_id", "player_id", "period", "event_id"):
            for actual in _matching_columns(df, column):
                values = pd.to_numeric(df[actual], errors="coerce")
                if (values.dropna() <= 0).any():
                    raise ValueError(f"{self.name}.{actual} must be positive")
        for column in ("time_seconds", "game_seconds", "score_home", "score_away",
                       "home_score", "away_score"):
            for actual in _matching_columns(df, column):
                values = pd.to_numeric(df[actual], errors="coerce")
                if (values.dropna() < 0).any():
                    raise ValueError(f"{self.name}.{actual} must be nonnegative")
                if column == "time_seconds" and (values.dropna() > 1200).any():
                    raise ValueError(f"{self.name}.{actual} exceeds 1200 seconds")

        def find_column(*names: str) -> str | None:
            for name in names:
                matches = _matching_columns(df, name)
                if matches:
                    return matches[0]
            return None

        home_score = find_column("score_home", "home_score")
        away_score = find_column("score_away", "away_score")
        score_diff = find_column("score_diff_for")
        event_team = find_column("event_team")
        home_team = find_column("home_team")
        away_team = find_column("away_team")
        if all((home_score, away_score, score_diff, event_team, home_team, away_team)):
            assert home_score and away_score and score_diff and event_team and home_team and away_team
            home = pd.to_numeric(df[home_score], errors="coerce")
            away = pd.to_numeric(df[away_score], errors="coerce")
            diff = pd.to_numeric(df[score_diff], errors="coerce")
            expected = (home - away).where(df[event_team] == df[home_team], away - home)
            known_side = (df[event_team] == df[home_team]) | (df[event_team] == df[away_team])
            if (known_side & diff.notna() & expected.notna() & (diff != expected)).any():
                raise ValueError(f"{self.name}.{score_diff} disagrees with the team scores")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class FeatureSetSpec:
    """Versioned registry entry for a feature set."""

    name: str
    version: str
    required_tables: tuple[str, ...]
    output_schema: str
    description: str

    def to_dict(self) -> dict[str, str | tuple[str, ...]]:
        return {
            "name": self.name,
            "version": self.version,
            "required_tables": self.required_tables,
            "output_schema": self.output_schema,
            "description": self.description,
        }


@dataclass(frozen=True, slots=True)
class TargetSpec:
    """Versioned registry entry for a target builder."""

    name: str
    version: str
    required_columns: tuple[str, ...]
    description: str

    def to_dict(self) -> dict[str, str | tuple[str, ...]]:
        return {
            "name": self.name,
            "version": self.version,
            "required_columns": self.required_columns,
            "description": self.description,
        }


@dataclass(slots=True)
class DatasetManifest:
    """Serializable manifest for dataset and ML artifact builds."""

    manifest_version: str
    league: str
    artifact_type: str
    schema_versions: dict[str, str]
    bundle_count: int
    game_ids: list[str] = field(default_factory=list)
    feature_sets: list[dict[str, Any]] = field(default_factory=list)
    target: dict[str, Any] | None = None
    engine: str = "pandas"
    metadata: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "league": self.league,
            "artifact_type": self.artifact_type,
            "schema_versions": dict(self.schema_versions),
            "bundle_count": self.bundle_count,
            "game_ids": list(self.game_ids),
            "feature_sets": list(self.feature_sets),
            "target": dict(self.target) if self.target is not None else None,
            "engine": self.engine,
            "metadata": dict(self.metadata),
        }


TABLE_SCHEMAS: dict[str, TableSchema] = {
    "pbp": TableSchema(
        name="pbp",
        version="2",
        required_columns=("game_id", "event_type", "period"),
        dtypes={
            "gameId": "Int64",
            "eventNumber": "Int64",
            "eventId": "Int64",
            "period": "Int64",
            "elapsedTime": "Int64",
            "homeScore": "Int64",
            "awayScore": "Int64",
            "score_diff_for": "Float64",
            "xCoord": "Float64",
            "yCoord": "Float64",
            "x_off": "Float64",
            "y_off": "Float64",
            "shot_distance_ft": "Float64",
            "shot_angle_deg": "Float64",
            "seconds_since_last_event": "Float64",
            "distance_from_last_event": "Float64",
            "event_speed_from_last_event": "Float64",
            "home_id_1": "Int64", "home_id_2": "Int64", "home_id_3": "Int64",
            "home_id_4": "Int64", "home_id_5": "Int64", "home_id_6": "Int64",
            "away_id_1": "Int64", "away_id_2": "Int64", "away_id_3": "Int64",
            "away_id_4": "Int64", "away_id_5": "Int64", "away_id_6": "Int64",
        },
        column_order=(
            # Game identity
            "gameId", "gameDate", "gameType",
            # Event identity
            "eventNumber", "eventId", "eventType", "eventDescription", "period", "timeInPeriod", "timeRemaining", "elapsedTime",
            # Score / teams
            "homeScore", "awayScore", "score_diff_for", "score_state", "homeTeam", "awayTeam", "eventTeam", "isHome",
            # Strength
            "gameStrength", "detailedGameStrength", "home_strength", "away_strength",
            # Event players
            "player1Id", "player1Name", "player2Id", "player2Name", "player3Id", "player3Name",
            # Coordinates (raw API)
            "xCoord", "yCoord",
            # Team-relative coordinates: offense always right (+x)
            "x_off", "y_off", "shot_distance_ft", "shot_angle_deg",
            # Sequence context
            "previous_event", "previous_event_team", "previous_event_same_team",
            "seconds_since_last_event", "distance_from_last_event", "event_speed_from_last_event",
            "is_shot_attempt", "is_unblocked_shot_attempt", "is_shot_on_goal", "is_rebound", "shot_danger_tier", "is_high_danger",
            # Home on-ice players (slots 1-6)
            "home_id_1", "home_fullName_1", "home_position_1",
            "home_id_2", "home_fullName_2", "home_position_2",
            "home_id_3", "home_fullName_3", "home_position_3",
            "home_id_4", "home_fullName_4", "home_position_4",
            "home_id_5", "home_fullName_5", "home_position_5",
            "home_id_6", "home_fullName_6", "home_position_6",
            # Away on-ice players (slots 1-6)
            "away_id_1", "away_fullName_1", "away_position_1",
            "away_id_2", "away_fullName_2", "away_position_2",
            "away_id_3", "away_fullName_3", "away_position_3",
            "away_id_4", "away_fullName_4", "away_position_4",
            "away_id_5", "away_fullName_5", "away_position_5",
            "away_id_6", "away_fullName_6", "away_position_6",
        ),
    ),
    "shifts": TableSchema(
        name="shifts",
        version="1",
        required_columns=("game_id", "player_id"),
        dtypes={"gameId": "Int64", "playerId": "Int64", "period": "Int64", "teamId": "Int64"},
        column_order=("gameId", "playerId", "period", "teamId"),
    ),
    "rosters": TableSchema(
        name="rosters",
        version="1",
        required_columns=("player_id",),
        dtypes={"playerId": "Int64", "teamId": "Int64"},
        column_order=("playerId", "fullName", "positionCode", "sweaterNumber", "teamId"),
    ),
    "matrix": TableSchema(
        name="matrix",
        version="1",
        dtypes={"player1Id": "Int64", "teamId": "Int64"},
        column_order=("player1Id", "player1Name", "isHome", "teamId"),
    ),
    "strengths": TableSchema(
        name="strengths",
        version="1",
        dtypes={"elapsedTime": "Int64"},
        column_order=("elapsedTime", "team_str_home", "team_str_away", "home_strength", "away_strength"),
    ),
    "replay_tracking": TableSchema(
        name="replay_tracking",
        version="1",
        required_columns=("event_id",),
        dtypes={
            "gameId": "Int64",
            "eventId": "Int64",
            "playerId": "Int64",
            "teamId": "Int64",
            "eventTeamId": "Int64",
            "timeStamp": "Float64",
            "rink_x": "Float64",
            "rink_y": "Float64",
        },
        column_order=("gameId", "eventId", "entity_id", "playerId", "teamId", "timeStamp", "rink_x", "rink_y"),
    ),
    "replay_features": TableSchema(
        name="replay_features",
        version="1",
        required_columns=("event_id",),
        dtypes={
            "gameId": "Int64",
            "eventId": "Int64",
            "playerId": "Int64",
            "teamId": "Int64",
            "eventTeamId": "Int64",
            "timeStamp": "Float64",
            "time_to_goal": "Float64",
            "distance_to_event": "Float64",
        },
        column_order=("gameId", "eventId", "entity_id", "playerId", "timeStamp", "time_to_goal", "distance_to_event"),
    ),
    "event_features": TableSchema(
        name="event_features",
        version="1",
        required_columns=("game_id",),
        dtypes={"gameId": "Int64", "eventId": "Int64", "seconds_remaining_in_period": "Float64", "seconds_elapsed_in_game": "Float64"},
        column_order=("gameId", "eventId", "eventType", "seconds_remaining_in_period", "seconds_elapsed_in_game", "score_diff_for", "score_diff_against"),
    ),
    "score_state_features": TableSchema(
        name="score_state_features",
        version="1",
        required_columns=("game_id",),
        dtypes={
            "gameId": "Int64",
            "eventId": "Int64",
            "score_for": "Float64",
            "score_against": "Float64",
            "score_diff_for": "Float64",
            "game_seconds": "Float64",
            "seconds_remaining_in_game": "Float64",
        },
        column_order=(
            "gameId",
            "eventId",
            "score_for",
            "score_against",
            "score_diff_for",
            "is_tied",
            "is_leading",
            "is_trailing",
            "game_seconds",
            "seconds_remaining_in_game",
        ),
    ),
    "training_features": TableSchema(
        name="training_features",
        version="1",
        required_columns=("game_id",),
        dtypes={"gameId": "Int64", "eventId": "Int64"},
        column_order=("gameId", "eventId", "eventType"),
    ),
    "toi_by_strength": TableSchema(
        name="toi_by_strength",
        version="1",
        required_columns=("strength", "seconds"),
        dtypes={"gameId": "Int64", "games_played": "Int64", "seconds": "Float64", "minutes": "Float64"},
        column_order=("gameId", "strength", "seconds", "minutes", "games_played"),
    ),
    "toi_by_player_and_strength": TableSchema(
        name="toi_by_player_and_strength",
        version="1",
        required_columns=("player1_id", "event_team", "strength", "seconds"),
        dtypes={"gameId": "Int64", "games_played": "Int64", "player1Id": "Int64", "seconds": "Float64", "minutes": "Float64"},
        column_order=("gameId", "player1Id", "player1Name", "eventTeam", "strength", "seconds", "minutes", "games_played"),
    ),
    "toi_by_player_and_score_state": TableSchema(
        name="toi_by_player_and_score_state",
        version="1",
        required_columns=("player1_id", "event_team", "score_diff", "score_state", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "player1Id": "Int64",
            "score_diff": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
        },
        column_order=("gameId", "player1Id", "player1Name", "eventTeam", "score_diff", "score_state", "seconds", "minutes", "games_played"),
    ),
    "on_ice_stats_by_player_strength": TableSchema(
        name="on_ice_stats_by_player_strength",
        version="1",
        required_columns=("player1_id", "event_team", "strength", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "player1Id": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
        },
        column_order=("gameId", "player1Id", "player1Name", "eventTeam", "strength", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "games_played"),
    ),
    "combo_on_ice_stats": TableSchema(
        name="combo_on_ice_stats",
        version="1",
        required_columns=("team", "opp", "strength", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
        },
        column_order=("gameId", "team", "opp", "team_combo", "opp_combo", "team_combo_pos", "opp_combo_pos", "strength", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "games_played"),
    ),
    "combo_on_ice_stats_both_teams": TableSchema(
        name="combo_on_ice_stats_both_teams",
        version="1",
        required_columns=("team", "opp", "strength", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
        },
        column_order=("gameId", "team", "opp", "team_combo", "opp_combo", "team_combo_pos", "opp_combo_pos", "strength", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "games_played"),
    ),
    "team_strength_aggregates": TableSchema(
        name="team_strength_aggregates",
        version="1",
        required_columns=("team", "opp", "strength", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
        },
        column_order=("gameId", "team", "opp", "strength", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "games_played"),
    ),
    "team_strength_score_state_aggregates": TableSchema(
        name="team_strength_score_state_aggregates",
        version="1",
        required_columns=("team", "opp", "strength", "score_diff", "score_state", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "score_diff": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
        },
        column_order=("gameId", "team", "opp", "strength", "score_diff", "score_state", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "games_played"),
    ),
    "score_adjusted_team_strength_aggregates": TableSchema(
        name="score_adjusted_team_strength_aggregates",
        version="1",
        required_columns=("team", "opp", "strength", "seconds"),
        dtypes={
            "gameId": "Int64",
            "games_played": "Int64",
            "seconds": "Float64",
            "minutes": "Float64",
            "CF": "Float64", "CA": "Float64", "FF": "Float64", "FA": "Float64",
            "SF": "Float64", "SA": "Float64", "GF": "Float64", "GA": "Float64",
            "xGF": "Float64", "xGA": "Float64", "PF": "Float64", "PA": "Float64",
            "score_adjustment_for_weight": "Float64",
            "score_adjustment_against_weight": "Float64",
        },
        column_order=("gameId", "team", "opp", "strength", "seconds", "minutes", "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA", "xGF", "xGA", "PF", "PA", "CF_per60", "CA_per60", "FF_per60", "FA_per60", "SF_per60", "SA_per60", "GF_per60", "GA_per60", "xGF_per60", "xGA_per60", "PF_per60", "PA_per60", "games_played"),
    ),
}


PUBLIC_TABLE_SCHEMAS: dict[str, TableSchema] = {
    "scrape_plays": TableSchema(
        name="scrape_plays",
        version="1",
        required_columns=("game_id", "event_id", "type_desc_key"),
        dtypes={"game_id": "Int64", "event_id": "Int64"},
        column_order=("game_id", "event_id", "type_desc_key"),
    ),
    "play_by_play": TableSchema(
        name="play_by_play",
        version="1",
        required_columns=("game_id", "event", "period", "time_seconds", "game_seconds", "league", "scraped_at"),
        dtypes={
            # timing / identity
            "game_id": "Int64",
            "event_id": "Int64",
            "event_owner_team_id": "Int64",
            "sort_order": "Int64",
            "period": "Int64",
            "time_seconds": "Float64",
            "game_seconds": "Float64",
            # scores
            "score_home": "Int64",
            "score_away": "Int64",
            "home_score": "Int64",
            "away_score": "Int64",
            "home_sog": "Int64",
            "away_sog": "Int64",
            # team / primary player
            "team_id": "Int64",
            "player_id": "Int64",
            "player_team_id": "Int64",
            # goal detail players
            "goal_player_id": "Int64",
            "assist1_player_id": "Int64",
            "assist2_player_id": "Int64",
            # shot / goalie
            "goalie_id": "Int64",
            "goalie_team_id": "Int64",
            "goalie_in_id": "Int64",
            "goalie_out_id": "Int64",
            # faceoff
            "home_player_id": "Int64",
            "visitor_player_id": "Int64",
            # on-ice players
            "plus_player1_id": "Int64",
            "plus_player2_id": "Int64",
            "plus_player3_id": "Int64",
            "plus_player4_id": "Int64",
            "plus_player5_id": "Int64",
            "plus_player6_id": "Int64",
            "minus_player1_id": "Int64",
            "minus_player2_id": "Int64",
            "minus_player3_id": "Int64",
            "minus_player4_id": "Int64",
            "minus_player5_id": "Int64",
            "minus_player6_id": "Int64",
        },
        column_order=(
            # game identity & timing
            "game_id", "event", "period", "time", "elapsed_time", "time_seconds", "game_seconds",
            # score state
            "score_home", "score_away", "home",
            # team / primary player
            "team_code", "team_id", "player_id",
            # shot & coordinate data
            "x", "y", "x_location", "y_location", "shot_distance_ft", "shot_angle_deg",
            "shot_type", "shot_type_description", "shot_quality_description", "quality",
            # goal detail
            "goal_player_id", "assist1_player_id", "assist2_player_id", "goal_type",
            "power_play", "empty_net", "penalty_shot", "short_handed",
            "game_winning", "game_tieing", "scorer_goal_num",
            # on-ice players
            "plus_player1_id", "plus_player2_id", "plus_player3_id", "plus_player4_id", "plus_player5_id",
            "minus_player1_id", "minus_player2_id", "minus_player3_id", "minus_player4_id", "minus_player5_id",
            # goalie
            "goalie_id", "goalie_team_id", "goalie_in_id", "goalie_out_id",
            # faceoff
            "home_player_id", "visitor_player_id", "home_win", "win_team_id",
            # penalty
            "player_served", "offence", "pp", "minutes", "minutes_formatted", "time_off_formatted",
            "penalty_class_id", "penalty_class", "lang_penalty_description", "bench",
            # metadata
            "league", "scraped_at",
        ),
    ),
    "player_stats": TableSchema(
        name="player_stats",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={
            "player_id": "Int64",
            "team_id": "Int64",
            "season": "Int64",
            "season_start_year": "Int64",
            "season_end_year": "Int64",
            "rookie": "Int64",
            "jersey_number": "Int64",
            "rank": "Int64",
            "gp": "Int64",
            "g": "Int64",
            "a": "Int64",
            "pts": "Int64",
            "gwg": "Int64",
            "ppg": "Int64",
            "ppa": "Int64",
            "shg": "Int64",
            "sha": "Int64",
            "sg": "Int64",
            "pim": "Int64",
            "s": "Int64",
            "plus_minus": "Int64",
            "sh": "Float64",
            "pts_gp": "Float64",
            "pim_gp": "Float64",
        },
        column_order=("player_id", "full_name", "first_name", "last_name", "name", "team_code", "team_id", "position", "jersey_number", "league", "scraped_at"),
    ),
    "schedule": TableSchema(
        name="schedule",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={
            "game_id": "Int64",
            "season": "Int64",
            "home_id": "Int64",
            "away_id": "Int64",
            "home_score": "Int64",
            "away_score": "Int64",
            "attendance": "Int64",
        },
        column_order=("game_id", "season", "date", "home_team", "away_team", "league", "scraped_at"),
    ),
    "roster": TableSchema(
        name="roster",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={"player_id": "Int64", "team_id": "Int64", "jersey_number": "Int64"},
        column_order=("player_id", "full_name", "name", "position", "jersey_number", "team_id", "league", "scraped_at"),
    ),
    "standings": TableSchema(
        name="standings",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={
            "team_id": "Int64",
            "points": "Int64",
            "wins": "Int64",
            "losses": "Int64",
            "ties": "Int64",
            "ot_losses": "Int64",
            "games_played": "Int64",
            "goals_for": "Int64",
            "goals_against": "Int64",
        },
        column_order=("team_id", "team_name", "team_code", "points", "league", "scraped_at"),
    ),
    "teams": TableSchema(
        name="teams",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={"id": "Int64", "team_id": "Int64", "franchise_id": "Int64"},
        column_order=("id", "team_id", "name", "team_name", "team_code", "source", "league", "scraped_at"),
    ),
    "teams_by_season": TableSchema(
        name="teams_by_season",
        version="1",
        required_columns=("season", "league", "scraped_at"),
        dtypes={"season": "Int64", "team_id": "Int64", "id": "Int64"},
        column_order=("season", "team_id", "team_name", "team_code", "league", "scraped_at"),
    ),
    "seasons": TableSchema(
        name="seasons",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={"id": "Int64", "season": "Int64"},
        column_order=("id", "season", "name", "league", "scraped_at"),
    ),
    "standings_by_date": TableSchema(
        name="standings_by_date",
        version="1",
        required_columns=("league", "scraped_at"),
        column_order=("team_name", "team_abbrev", "points", "league", "scraped_at"),
    ),
    "team_stats": TableSchema(
        name="team_stats",
        version="1",
        required_columns=("league", "scraped_at"),
        dtypes={"player_id": "Int64", "sweater_number": "Int64"},
        column_order=("player_id", "first_name_default", "last_name_default", "team_abbrev", "league", "scraped_at"),
    ),
    "draft": TableSchema(
        name="draft",
        version="1",
        required_columns=("year", "source"),
        dtypes={"year": "Int64", "round": "Int64", "pick_in_round": "Int64", "overall_pick": "Int64", "player_id": "Int64", "team_id": "Int64"},
        column_order=("year", "round", "pick_in_round", "overall_pick", "player_id", "team_id", "source", "scraped_on"),
    ),
    "draft_records": TableSchema(
        name="draft_records",
        version="1",
        required_columns=("year", "source"),
        dtypes={"year": "Int64", "draft_year": "Int64", "round": "Int64", "pick_in_round": "Int64", "overall_pick": "Int64", "player_id": "Int64", "team_id": "Int64"},
        column_order=("year", "draft_year", "round", "pick_in_round", "overall_pick", "player_id", "team_id", "source", "scraped_on"),
    ),
    "team_draft_history": TableSchema(
        name="team_draft_history",
        version="1",
        required_columns=("source",),
        dtypes={"draft_year": "Int64", "round": "Int64", "pick_in_round": "Int64", "overall_pick": "Int64", "player_id": "Int64", "team_id": "Int64"},
        column_order=("draft_year", "round", "pick_in_round", "overall_pick", "player_id", "team_id", "source", "scraped_on"),
    ),
    "central_scouting_rankings": TableSchema(
        name="central_scouting_rankings",
        version="1",
        required_columns=("draft_year", "category_id", "category_key", "rank", "source"),
        dtypes={"draft_year": "Int64", "category_id": "Int64", "rank": "Int64", "midterm_rank": "Int64"},
        column_order=("draft_year", "category_id", "category_key", "category_name", "rank", "first_name", "last_name", "position_code", "source", "scraped_on"),
    ),
    "goal_replay_tracking": TableSchema(
        name="goal_replay_tracking",
        version="1",
        required_columns=("event_id",),
        dtypes={
            "game_id": "Int64",
            "event_id": "Int64",
            "player_id": "Int64",
            "team_id": "Int64",
            "time_stamp": "Float64",
            "x": "Float64",
            "y": "Float64",
            "raw_x": "Float64",
            "raw_y": "Float64",
            "rink_x": "Float64",
            "rink_y": "Float64",
        },
        column_order=("game_id", "event_id", "entity_id", "player_id", "team_id", "time_stamp", "x", "y", "raw_x", "raw_y", "rink_x", "rink_y"),
    ),
    "goal_replay_summary": TableSchema(
        name="goal_replay_summary",
        version="1",
        required_columns=("entity_id",),
        dtypes={"game_id": "Int64", "event_id": "Int64", "player_id": "Int64", "team_id": "Int64", "frames_tracked": "Int64"},
        column_order=("game_id", "event_id", "entity_id", "player_id", "frames_tracked"),
    ),
    "goal_replay_features": TableSchema(
        name="goal_replay_features",
        version="1",
        required_columns=("event_id",),
        dtypes={"game_id": "Int64", "event_id": "Int64", "player_id": "Int64", "time_to_goal": "Float64", "distance_to_event": "Float64"},
        column_order=("game_id", "event_id", "entity_id", "player_id", "time_to_goal", "distance_to_event"),
    ),
    "html_pbp": TableSchema(
        name="html_pbp",
        version="1",
        required_columns=("event", "period", "time"),
        column_order=("event", "period", "time", "description"),
    ),
    "shifts": TableSchema(
        name="public_shifts",
        version="1",
        required_columns=("player_id", "period"),
        column_order=("game_id", "player_id", "team_id", "period", "start_time", "end_time", "duration"),
    ),
    "game_pbp": TableSchema(
        name="game_pbp",
        version="1",
        required_columns=("game_id", "event_type", "period"),
        dtypes={
            "game_id": "Int64",
            "event_number": "Int64",
            "event_id": "Int64",
            "period": "Int64",
            "elapsed_time": "Int64",
            "home_score": "Int64",
            "away_score": "Int64",
            "team_id": "Int64",
            "player1_id": "Int64",
            "player2_id": "Int64",
            "player3_id": "Int64",
            "seconds_since_last_event": "Float64",
            "distance_from_last_event": "Float64",
            "event_speed_from_last_event": "Float64",
            "shot_distance_ft": "Float64",
            "shot_angle_deg": "Float64",
        },
        column_order=("game_id", "game_date", "game_type", "event_number", "event_id", "event_type", "event_description", "period", "time_in_period", "time_remaining", "elapsed_time"),
    ),
    "shift_events": TableSchema(
        name="shift_events",
        version="1",
        required_columns=("event", "period"),
        column_order=("player_id", "event", "period", "time", "elapsed_time"),
    ),
    "on_ice_long": TableSchema(
        name="on_ice_long",
        version="1",
        required_columns=("player_id",),
        column_order=("player_id", "full_name", "team_id", "is_home", "event_team"),
    ),
    "on_ice_wide": TableSchema(name="on_ice_wide", version="1"),
    "seconds_matrix": TableSchema(name="seconds_matrix", version="1"),
    "strengths_by_second": TableSchema(
        name="strengths_by_second",
        version="1",
        column_order=("team_str_home", "team_str_away", "home_strength", "away_strength"),
    ),
    "toi_by_strength_all": TableSchema(name="toi_by_strength_all", version="1"),
    "shared_toi_teammates": TableSchema(name="shared_toi_teammates", version="1"),
    "shared_toi_opponents": TableSchema(name="shared_toi_opponents", version="1"),
    "on_ice_stats": TableSchema(name="on_ice_stats", version="1"),
    "combo_on_ice_stats": TableSchema(name="combo_on_ice_stats", version="1"),
    "team_strength_aggregates_public": TableSchema(name="team_strength_aggregates_public", version="1"),
}


def normalize_public_table(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Normalize a public client DataFrame against its registered schema."""
    schema = PUBLIC_TABLE_SCHEMAS.get(table_name)
    if schema is None:
        return df.copy()
    out = df.copy()
    for column in schema.required_columns:
        if not any(candidate in out.columns for candidate in _column_candidates(column)):
            out[column] = pd.NA

    out = schema.normalize(out)
    if len(out) > 0:
        required_aliases = {
            alias
            for column in schema.required_columns
            for alias in _column_candidates(column)
        }
        empty_columns = [
            column for column in out.columns
            if column not in required_aliases and out[column].isna().all()
        ]
        if empty_columns:
            out = out.drop(columns=empty_columns)
    return out


def validate_public_table(df: pd.DataFrame, table_name: str, *, strict: bool = False) -> pd.DataFrame:
    """Validate a public client DataFrame; strict mode checks core values too."""
    schema = PUBLIC_TABLE_SCHEMAS.get(table_name)
    if schema is not None:
        schema.validate(df, strict=strict)
    elif strict:
        raise ValueError(f"Unknown public table schema: {table_name}")
    return df
