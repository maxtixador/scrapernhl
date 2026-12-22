"""NHL-specific utility helpers and compatibility constants.

This module owns small helper functions that were historically embedded inside
the legacy NHL monolith. They are used by the NHL game pipeline and legacy
import surface, but they are not themselves part of the HTML parsing or
scraper orchestration layers.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pandas as pd

from scrapernhl.core.http import fetch_html, fetch_html_async, fetch_json
from scrapernhl.core.utils import json_normalize, time_str_to_seconds

EVENT_MAPPING: dict[str, str] = {
    "blocked-shot": "BLOCK",
    "delayed-penalty": "DELPEN",
    "faceoff": "FAC",
    "giveaway": "GIVE",
    "goal": "GOAL",
    "hit": "HIT",
    "missed-shot": "MISS",
    "penalty": "PENL",
    "shot-on-goal": "SHOT",
    "stoppage": "STOP",
    "takeaway": "TAKE",
    "game-end": "GEND",
    "period-end": "PEND",
    "period-start": "PSTR",
    "shootout-completed": "SOC",
}


def _coerce_coord(value: object) -> float:
    """Best-effort float coercion for raw coordinate values."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float | str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _group_merge_index(
    df: pd.DataFrame,
    keys: Sequence[str],
    out_col: str = "merge_idx",
) -> pd.Series:
    """Build a stable merge-index for duplicate-key alignment.

    This uses direct grouped ``cumcount()`` rather than string concatenation so
    the helper remains efficient on large NHL play-by-play tables.
    """
    return df.groupby(list(keys), sort=False, dropna=False).cumcount().rename(out_col)


def _dedup_cols(cols: pd.Index) -> pd.Index:
    """Deduplicate repeated column names by adding numeric suffixes."""
    seen: dict[str, int] = {}
    out: list[str] = []
    for col in cols:
        if col not in seen:
            seen[col] = 0
            out.append(col)
        else:
            seen[col] += 1
            out.append(f"{col}_{seen[col]}")
    return pd.Index(out)


def _add_normalized_coordinates(events: list[Any]) -> list[Any]:
    """Add normalized coordinate fields to raw NHL event dicts in place."""
    for event in events:
        details = event.get("details", {}) if isinstance(event, dict) else {}
        x_coord: object = details.get("x_coord") or details.get("xCoord")
        y_coord: object = details.get("y_coord") or details.get("yCoord")

        xf = _coerce_coord(x_coord)
        yf = _coerce_coord(y_coord)

        event["x_normalized"] = xf
        event["y_normalized"] = yf
        event["distance_from_goal"] = (xf**2 + yf**2) ** 0.5

    return events


__all__ = [
    "EVENT_MAPPING",
    "_add_normalized_coordinates",
    "_dedup_cols",
    "_group_merge_index",
    "fetch_html",
    "fetch_html_async",
    "fetch_json",
    "json_normalize",
    "time_str_to_seconds",
]
