"""Dataset-oriented helpers and stable bundle artifacts."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import polars as pl

from .schema import TABLE_SCHEMAS, DatasetManifest

_ANALYTICS_ABBREVS = frozenset({
    "CF", "CA", "FF", "FA", "SF", "SA", "GF", "GA",
    "xGF", "xGA", "PF", "PA",
    "CF%", "FF%", "SF%", "GF%", "xGF%",
    "CF_per60", "CA_per60", "FF_per60", "FA_per60",
    "SF_per60", "SA_per60", "GF_per60", "GA_per60",
    "xGF_per60", "xGA_per60", "PF_per60", "PA_per60",
})


def _to_snake_case(name: str) -> str:
    if name in _ANALYTICS_ABBREVS:
        return name
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    text = re.sub(r"[^0-9A-Za-z]+", "_", text)
    return text.strip("_").lower()


def _apply_column_style(df: pd.DataFrame, column_style: str) -> pd.DataFrame:
    if column_style == "preserve":
        return df
    if column_style != "snake_case":
        raise ValueError("column_style must be 'preserve' or 'snake_case'")
    return df.rename(columns={col: _to_snake_case(col) for col in df.columns})


def _separate_shift_duration(df: pd.DataFrame) -> pd.DataFrame:
    if not {"event_type", "duration"}.issubset(df.columns):
        return df
    shift_rows = df["event_type"].astype("string").str.lower().isin(["on", "off"])
    if not df.loc[shift_rows, "duration"].notna().any():
        return df
    out = df.copy()
    shift_duration = out["duration"].where(shift_rows).astype("string")
    if "shift_duration" in out.columns:
        shift_duration = out["shift_duration"].astype("string").combine_first(shift_duration)
    out["shift_duration"] = shift_duration
    out["duration"] = pd.to_numeric(out["duration"].mask(shift_rows), errors="raise")
    return out


def normalize_table(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Normalize a known bundle table to deterministic dtypes and column order."""
    schema = TABLE_SCHEMAS.get(table_name)
    if schema is None:
        return df.copy()
    return schema.normalize(df)


def validate_table(df: pd.DataFrame, table_name: str, *, strict: bool = False) -> pd.DataFrame:
    """Validate a known table against its registered schema contract."""
    schema = TABLE_SCHEMAS.get(table_name)
    if schema is not None:
        schema.validate(df, strict=strict)
    elif strict:
        raise ValueError(f"Unknown table schema: {table_name}")
    return df


def table_schema_versions(table_names: list[str]) -> dict[str, str]:
    return {
        table_name: TABLE_SCHEMAS[table_name].version
        for table_name in table_names
        if table_name in TABLE_SCHEMAS
    }


@dataclass(slots=True)
class GameBundle:
    """Stable artifact for one scraped game's tabular outputs."""

    league: str
    game_id: str
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.game_id = str(self.game_id)
        self.tables = {
            table_name: _apply_column_style(normalize_table(frame.copy(), table_name), "snake_case")
            for table_name, frame in self.tables.items()
        }
        if "pbp" in self.tables:
            self.tables["pbp"] = _separate_shift_duration(self.tables["pbp"])
        self.metadata = dict(self.metadata)
        self.metadata.setdefault("schema_version", "1")
        self.metadata.setdefault("table_schema_versions", table_schema_versions(list(self.tables)))

    @property
    def table_names(self) -> list[str]:
        return list(self.tables.keys())

    @property
    def manifest(self) -> DatasetManifest:
        return DatasetManifest(
            manifest_version="1",
            league=self.league,
            artifact_type="game_bundle",
            schema_versions=self.metadata.get("table_schema_versions", {}),
            bundle_count=1,
            game_ids=[self.game_id],
            engine="pandas",
            metadata={"game_id": self.game_id, **self.metadata},
        )

    def table(self, name: str) -> pd.DataFrame:
        return self.tables[name]

    def validate_tables(self, *, strict: bool = False) -> None:
        """Validate registered tables, optionally checking core data quality."""
        for table_name, frame in self.tables.items():
            validate_table(frame, table_name, strict=strict)

    def to_polars(self, name: str, lazy: bool = False) -> pl.DataFrame | pl.LazyFrame:
        """Return a Polars view of a table."""
        frame = pl.from_pandas(self.table(name))
        return frame.lazy() if lazy else frame

    def transform(
        self,
        transforms: dict[str, Any],
        engine: str = "pandas",
    ) -> GameBundle:
        """Apply per-table transforms using pandas, Polars, or Polars LazyFrame."""
        tables = {table_name: frame.copy() for table_name, frame in self.tables.items()}
        for table_name, transform in transforms.items():
            if table_name not in tables:
                continue
            if engine == "pandas":
                result = transform(tables[table_name].copy())
            elif engine == "polars":
                result = transform(pl.from_pandas(tables[table_name]))
            elif engine == "polars_lazy":
                result = transform(pl.from_pandas(tables[table_name]).lazy())
            else:
                raise ValueError("engine must be 'pandas', 'polars', or 'polars_lazy'")

            if isinstance(result, pl.LazyFrame):
                result = result.collect()
            if isinstance(result, pl.DataFrame):
                tables[table_name] = normalize_table(result.to_pandas(), table_name)
            elif isinstance(result, pd.DataFrame):
                tables[table_name] = normalize_table(result, table_name)
            else:
                raise TypeError("Transforms must return pandas, Polars, or Polars LazyFrame outputs")

        metadata = dict(self.metadata)
        metadata["transform_engine"] = engine
        return GameBundle(league=self.league, game_id=self.game_id, tables=tables, metadata=metadata)

    def to_parquet(self, directory: str | Path, column_style: str = "preserve") -> Path:
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)

        payload = self.manifest.to_dict() | {
            "table_names": self.table_names,
            "column_style": column_style,
            "metadata": self.metadata,
        }
        (out_dir / "bundle.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

        for table_name, frame in self.tables.items():
            styled = _apply_column_style(frame.copy(), column_style)
            pl.from_pandas(styled).write_parquet(out_dir / f"{table_name}.parquet")

        return out_dir

    @classmethod
    def from_parquet(cls, directory: str | Path) -> GameBundle:
        in_dir = Path(directory)
        payload = json.loads((in_dir / "bundle.json").read_text(encoding="utf-8"))
        tables = {
            table_name: pl.read_parquet(in_dir / f"{table_name}.parquet").to_pandas()
            for table_name in payload.get("table_names", [])
        }
        return cls(
            league=payload["league"],
            game_id=str(payload["game_ids"][0] if payload.get("game_ids") else payload.get("metadata", {}).get("game_id")),
            tables=tables,
            metadata=payload.get("metadata", {}),
        )


def _coerce_object_cols_for_polars(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize nullable string columns without stringifying other objects."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object and all(
            isinstance(value, str) or (pd.api.types.is_scalar(value) and pd.isna(value))
            for value in out[col]
        ):
            out[col] = out[col].astype(pd.StringDtype())
    return out


def build_historical_table(
    bundles: list[GameBundle],
    table: str = "pbp",
    engine: str = "pandas",
) -> pd.DataFrame | pl.DataFrame | pl.LazyFrame:
    """Concatenate one table across many bundles."""
    frames = [bundle.table(table) for bundle in bundles if table in bundle.tables]
    if not frames:
        if engine == "polars_lazy":
            return pl.DataFrame().lazy()
        return pl.DataFrame() if engine == "polars" else pd.DataFrame()

    normalized = [normalize_table(frame, table) for frame in frames]
    if engine == "pandas":
        return normalize_table(pd.concat(normalized, ignore_index=True), table)
    if engine in ("polars", "polars_lazy"):
        pl_frames = [pl.from_pandas(_coerce_object_cols_for_polars(frame)) for frame in normalized]
        if engine == "polars":
            return pl.concat(pl_frames, how="diagonal_relaxed")
        return pl.concat([f.lazy() for f in pl_frames], how="diagonal_relaxed")
    raise ValueError("engine must be 'pandas', 'polars', or 'polars_lazy'")


def benchmark_historical_engines(
    bundles: list[GameBundle],
    *,
    table: str = "pbp",
    repetitions: int = 3,
) -> pd.DataFrame:
    """Benchmark dataset-level historical table assembly across available engines.

    This is notebook-friendly and intentionally lightweight: it measures the
    package's real public build path instead of a synthetic inner loop.
    """
    rows: list[dict[str, object]] = []
    for engine in ("pandas", "polars", "polars_lazy"):
        timings: list[float] = []
        for _ in range(max(repetitions, 1)):
            started = time.perf_counter()
            result = build_historical_table(bundles, table=table, engine=engine)
            if isinstance(result, pl.LazyFrame):
                result.collect()
            timings.append(time.perf_counter() - started)
        rows.append(
            {
                "table": table,
                "engine": engine,
                "mean_seconds": round(sum(timings) / len(timings), 6),
                "min_seconds": round(min(timings), 6),
                "max_seconds": round(max(timings), 6),
            }
        )
    return pd.DataFrame(rows).sort_values("mean_seconds").reset_index(drop=True)


def build_dataset_manifest(
    bundles: list[GameBundle],
    *,
    artifact_type: str,
    feature_sets: list[dict[str, Any]] | None = None,
    target: dict[str, Any] | None = None,
    engine: str = "pandas",
    metadata: dict[str, Any] | None = None,
) -> DatasetManifest:
    """Build a reproducible manifest for a bundle-derived dataset artifact."""
    league = bundles[0].league if bundles else "unknown"
    schema_versions: dict[str, str] = {}
    for bundle in bundles:
        schema_versions.update(bundle.metadata.get("table_schema_versions", {}))
    return DatasetManifest(
        manifest_version="1",
        league=league,
        artifact_type=artifact_type,
        schema_versions=schema_versions,
        bundle_count=len(bundles),
        game_ids=[bundle.game_id for bundle in bundles],
        feature_sets=feature_sets or [],
        target=target,
        engine=engine,
        metadata=metadata or {},
    )
