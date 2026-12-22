"""On-ice list shaping helpers for NHL event assembly."""

from __future__ import annotations

import ast
from typing import Any

import numpy as np
import pandas as pd


def ensure_list(x: Any) -> list:
    """Coerce on-ice column values to a plain list."""
    if isinstance(x, list):
        return x
    if isinstance(x, tuple | set):
        return list(x)
    if x is None:
        return []
    try:
        if isinstance(x, float) and np.isnan(x):
            return []
    except Exception:
        pass
    if isinstance(x, str):
        s = x.strip()
        if (s.startswith("[") and s.endswith("]")) or (s.startswith("(") and s.endswith(")")):
            try:
                val = ast.literal_eval(s)
                if isinstance(val, list | tuple | set):
                    return list(val)
            except Exception:
                pass
        if "," in s:
            return [t.strip() for t in s.split(",") if t.strip()]
    return []


def build_on_ice_long(df: pd.DataFrame) -> pd.DataFrame:
    """Convert list-based on-ice columns into a tidy long table."""
    records: list[dict[str, Any]] = []

    for _, row in df.iterrows():
        for side in ("home", "away"):
            ids = ensure_list(row.get(f"{side}_on_id"))
            names = ensure_list(row.get(f"{side}_on_full_name"))

            if len(names) < len(ids):
                names = names + [None] * (len(ids) - len(names))

            for slot, (pid, pname) in enumerate(zip(ids, names, strict=False), start=1):
                records.append(
                    {
                        "gameId": row.get("gameId", pd.NA),
                        "elapsedTime": row.get("elapsedTime", pd.NA),
                        "Per": row.get("Per", pd.NA),
                        "Event": row.get("Event", pd.NA),
                        "team_side": side,
                        "slot_index": slot,
                        "player_id": pid,
                        "player_name": pname,
                    }
                )

    return pd.DataFrame.from_records(records)


def build_on_ice_wide(
    df: pd.DataFrame,
    *,
    max_skaters: int = 6,
    include_goalie: bool = True,
    drop_list_cols: bool = False,
) -> pd.DataFrame:
    """Materialize wide skater/goalie columns from list-based on-ice columns."""
    new_cols_records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        out: dict[str, Any] = {}

        for side in ("home", "away"):
            ids_all = ensure_list(row.get(f"{side}_on_id"))
            names_all = ensure_list(row.get(f"{side}_on_full_name"))
            goalie_ids = ensure_list(row.get(f"{side}Goalie_on_id"))
            goalie_names = ensure_list(row.get(f"{side}Goalie_on_full_name"))

            id_name_pairs = list(zip(ids_all, names_all, strict=False))
            id_to_name = {pid: pname for pid, pname in id_name_pairs if pid is not None}

            gid_set = set(goalie_ids) if goalie_ids else set()
            skater_ids = [pid for pid in ids_all if pid not in gid_set]
            skater_names = [id_to_name.get(pid) for pid in skater_ids]

            if len(skater_ids) < max_skaters:
                skater_ids = skater_ids + [None] * (max_skaters - len(skater_ids))
                skater_names = skater_names + [None] * (max_skaters - len(skater_names))
            else:
                skater_ids = skater_ids[:max_skaters]
                skater_names = skater_names[:max_skaters]

            for i in range(1, max_skaters + 1):
                out[f"{side}_skater_id_{i}"] = skater_ids[i - 1]
                out[f"{side}_skater_name_{i}"] = skater_names[i - 1]

            if include_goalie:
                g_id = goalie_ids[0] if goalie_ids else None
                g_nm = goalie_names[0] if goalie_names else None
                if g_id is None and ids_all:
                    leftovers = [pid for pid in ids_all if pid not in skater_ids]
                    if len(leftovers) == 1:
                        g_id = leftovers[0]
                        g_nm = id_to_name.get(g_id)
                out[f"{side}_goalie_id"] = g_id
                out[f"{side}_goalie_name"] = g_nm

        new_cols_records.append(out)

    wide_cols_df = pd.DataFrame.from_records(new_cols_records, index=df.index)
    out_df = pd.concat([df, wide_cols_df], axis=1)

    if drop_list_cols:
        drop_candidates = [
            "home_on_id",
            "away_on_id",
            "home_on_full_name",
            "away_on_full_name",
            "homeGoalie_on_id",
            "awayGoalie_on_id",
            "homeGoalie_on_full_name",
            "awayGoalie_on_full_name",
        ]
        out_df = out_df.drop(columns=[c for c in drop_candidates if c in out_df.columns], errors="ignore")

    return out_df
