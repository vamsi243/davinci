"""Pointer-based local dataset store powered by DuckDB (with pandas fallback).

Raw rows stay on disk / in DuckDB and are never sent to the LLM or frontend.
Only DatasetMetadata (schema, row counts, null profiles) and compact aggregated
slices (typically 5–200 summary rows) ever cross the AG-UI boundary.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.agent.schemas import ColumnProfile, DatasetMetadata, TransformationSpec
from app.intake.transform_template import is_utf8

try:
    import duckdb  # type: ignore

    HAS_DUCKDB = True
except ImportError:  # pragma: no cover
    duckdb = None
    HAS_DUCKDB = False


def _sanitize_ident(name: str) -> str:
    """Quote any column name safely, including names with spaces or symbols."""
    return '"' + name.replace('"', '""') + '"'


@dataclass
class RegisteredDataset:
    dataset_id: str
    name: str
    path: Path
    source_format: str
    metadata: DatasetMetadata


class PointerStore:
    """Manages local dataset pointers and executes zero-raw-row aggregations."""

    def __init__(self, data_dir: Path, sample_rows: int = 120_000) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sample_rows = sample_rows
        self._datasets: dict[str, RegisteredDataset] = {}
        self._df_cache: dict[str, pd.DataFrame] = {}
        self._conn = duckdb.connect(":memory:") if HAS_DUCKDB else None
        self._ensure_sample_dataset()

    def _ensure_sample_dataset(self) -> None:
        sample_id = "ds_anz_enterprise_2026"
        sample_path = self.data_dir / "anz_enterprise_revenue_2026.csv"
        if not sample_path.exists():
            self._generate_sample_dataset(sample_path, self.sample_rows)
        self.register_file(
            path=sample_path,
            name="ANZ Enterprise Revenue 2026",
            dataset_id=sample_id,
        )

    def _generate_sample_dataset(self, output_path: Path, n_rows: int) -> None:
        """Generate a realistic multi-dimensional dataset with planted analytical signals:
        - Q3 2026 revenue dip driven by NSW + Core Platform
        - Nov 2026 positive anomaly spike in NSW (Enterprise Cloud Analytics renewals)
        - Strong Pareto concentration across product lines
        - Negative correlation between discount_pct and margin_pct
        - ~2.4% null order_date rows to demonstrate AG-UI Human-in-the-Loop Interrupts
        """
        rng = np.random.default_rng(42)

        months = pd.date_range("2026-01-01", "2026-12-01", freq="MS")
        month_weights = np.array(
            [0.078, 0.080, 0.086, 0.088, 0.091, 0.094, 0.072, 0.064, 0.066, 0.090, 0.112, 0.079]
        )
        month_weights = month_weights / month_weights.sum()
        month_idx = rng.choice(len(months), size=n_rows, p=month_weights)
        day_offsets = rng.integers(0, 28, size=n_rows)
        dates = months[month_idx] + pd.to_timedelta(day_offsets, unit="D")

        regions = np.array(["NSW", "VIC", "QLD", "WA", "SA", "NZ"])
        region_probs = np.array([0.33, 0.25, 0.16, 0.11, 0.07, 0.08])
        region_col = rng.choice(regions, size=n_rows, p=region_probs)

        products = np.array(
            ["Cloud Analytics", "Core Platform", "Advisory AI", "Data Vault", "Edge Sync"]
        )
        product_probs = np.array([0.34, 0.29, 0.18, 0.12, 0.07])
        product_col = rng.choice(products, size=n_rows, p=product_probs)

        segments = np.array(["Enterprise", "Mid-Market", "SMB"])
        segment_probs = np.array([0.38, 0.37, 0.25])
        segment_col = rng.choice(segments, size=n_rows, p=segment_probs)

        base_price = np.where(
            product_col == "Cloud Analytics",
            480.0,
            np.where(
                product_col == "Core Platform",
                410.0,
                np.where(
                    product_col == "Advisory AI",
                    340.0,
                    np.where(product_col == "Data Vault", 220.0, 140.0),
                ),
            ),
        )
        seg_mult = np.where(
            segment_col == "Enterprise", 1.85, np.where(segment_col == "Mid-Market", 1.15, 0.65)
        )
        units = np.maximum(1, rng.poisson(3.2, size=n_rows))
        discount_pct = np.clip(rng.normal(11.5, 5.2, size=n_rows), 0.0, 35.0)

        # Planted Q3 drop (July-Sept) concentrated in NSW + Core Platform
        is_q3 = (month_idx >= 6) & (month_idx <= 8)
        q3_drag = np.where(
            is_q3 & (region_col == "NSW") & (product_col == "Core Platform"),
            0.48,
            np.where(is_q3 & (region_col == "NSW"), 0.78, np.where(is_q3, 0.92, 1.0)),
        )

        # Planted Nov 2026 spike in NSW Enterprise Cloud Analytics
        is_nov = month_idx == 10
        nov_boost = np.where(
            is_nov & (region_col == "NSW") & (product_col == "Cloud Analytics"),
            1.72,
            np.where(is_nov & (region_col == "NSW"), 1.28, 1.0),
        )

        noise = rng.lognormal(mean=0.0, sigma=0.22, size=n_rows)
        revenue = np.round(
            base_price * seg_mult * units * (1.0 - discount_pct / 100.0) * q3_drag * nov_boost * noise,
            2,
        )

        # Strong realistic inverse correlation between discount_pct and margin_pct
        margin_pct = np.round(
            np.clip(64.0 - 0.85 * discount_pct + rng.normal(0.0, 3.8, size=n_rows), 12.0, 82.0),
            2,
        )

        date_strings = pd.Series(dates.strftime("%Y-%m-%d"))
        null_mask = rng.random(n_rows) < 0.024
        date_strings[null_mask] = ""

        df = pd.DataFrame(
            {
                "order_id": [f"ORD-{100000 + i}" for i in range(n_rows)],
                "order_date": date_strings,
                "region": region_col,
                "product_line": product_col,
                "segment": segment_col,
                "revenue": revenue,
                "units": units,
                "discount_pct": np.round(discount_pct, 2),
                "margin_pct": margin_pct,
            }
        )
        df.to_csv(output_path, index=False)

    def register_file(
        self, path: Path, name: str | None = None, dataset_id: str | None = None
    ) -> DatasetMetadata:
        ds_id = dataset_id or f"ds_{uuid.uuid4().hex[:10]}"
        suffix = path.suffix.lower().lstrip(".")
        source_format = "parquet" if suffix == "parquet" else "csv"
        display_name = name or path.stem.replace("_", " ").title()

        if self._conn is not None:
            view_name = f"v_{ds_id}"
            file = path.as_posix().replace("'", "''")
            encoding = "utf-8" if source_format == "parquet" or is_utf8(path) else "latin-1"
            reader = (
                f"read_parquet('{file}')"
                if source_format == "parquet"
                else f"read_csv_auto('{file}', nullstr=['', 'NULL', 'null', 'NA', 'N/A'], encoding='{encoding}')"
            )
            self._conn.execute(f"CREATE OR REPLACE VIEW {view_name} AS SELECT * FROM {reader}")
            metadata = self._profile_duckdb(ds_id, display_name, path, source_format, view_name)
        else:
            df = pd.read_parquet(path) if source_format == "parquet" else pd.read_csv(path)
            self._df_cache[ds_id] = df
            metadata = self._profile_pandas(ds_id, display_name, path, source_format, df)

        self._datasets[ds_id] = RegisteredDataset(
            dataset_id=ds_id,
            name=display_name,
            path=path,
            source_format=source_format,
            metadata=metadata,
        )
        return metadata

    def _infer_semantic_type(self, col_name: str, dtype_str: str, distinct: int, total: int) -> str:
        low = col_name.lower()
        dt_low = dtype_str.lower()
        if dt_low.startswith(("date", "timestamp")):  # by type: "lifetime_value" is not a date
            return "date"
        low = re.sub(r"[^a-z0-9]+", "_", low).strip("_")
        if low.endswith("_id") or low == "id" or (distinct == total and total > 100 and "int" not in dt_low and "float" not in dt_low and "double" not in dt_low):
            return "id"
        if any(k in dt_low for k in ("int", "float", "double", "decimal", "numeric", "bigint")):
            return "numeric"
        return "categorical"

    def _profile_duckdb(
        self, ds_id: str, name: str, path: Path, source_format: str, view_name: str
    ) -> DatasetMetadata:
        assert self._conn is not None
        row_count = int(self._conn.execute(f"SELECT COUNT(*) FROM {view_name}").fetchone()[0])
        desc_rows = self._conn.execute(f"DESCRIBE {view_name}").fetchall()

        columns: list[ColumnProfile] = []
        quality_alerts: list[dict[str, Any]] = []

        for col_name, col_type, *_ in desc_rows:
            ident = _sanitize_ident(col_name)
            null_count, distinct_count = self._conn.execute(
                f"SELECT COUNT(*) - COUNT({ident}), COUNT(DISTINCT {ident}) FROM {view_name}"
            ).fetchone()
            null_count = int(null_count)
            distinct_count = int(distinct_count)
            null_pct = round((null_count / row_count) * 100, 2) if row_count else 0.0
            sem = self._infer_semantic_type(col_name, str(col_type), distinct_count, row_count)

            min_val: str | float | None = None
            max_val: str | float | None = None
            if sem in ("numeric", "date"):
                mn, mx = self._conn.execute(
                    f"SELECT MIN({ident}), MAX({ident}) FROM {view_name}"
                ).fetchone()
                min_val = float(mn) if sem == "numeric" and mn is not None else (str(mn) if mn is not None else None)
                max_val = float(mx) if sem == "numeric" and mx is not None else (str(mx) if mx is not None else None)

            samples_q = self._conn.execute(
                f"SELECT DISTINCT CAST({ident} AS VARCHAR) FROM {view_name} WHERE {ident} IS NOT NULL LIMIT 5"
            ).fetchall()
            samples = [str(r[0]) for r in samples_q]

            columns.append(
                ColumnProfile(
                    name=col_name,
                    dtype=str(col_type),
                    semantic_type=sem,  # type: ignore[arg-type]
                    null_count=null_count,
                    null_pct=null_pct,
                    distinct_count=distinct_count,
                    min_value=min_val,
                    max_value=max_val,
                    sample_values=samples,
                )
            )
            if null_count > 0 and sem == "date":
                quality_alerts.append(
                    {
                        "type": "null_dates",
                        "column": col_name,
                        "affected_rows": null_count,
                        "affected_pct": null_pct,
                        "message": f"Found {null_count:,} null dates ({null_pct}%) in {col_name}.",
                    }
                )

        return DatasetMetadata(
            dataset_id=ds_id,
            name=name,
            source_format=source_format,  # type: ignore[arg-type]
            row_count=row_count,
            column_count=len(columns),
            size_bytes=path.stat().st_size,
            created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
            columns=columns,
            quality_alerts=quality_alerts,
        )

    def _profile_pandas(
        self, ds_id: str, name: str, path: Path, source_format: str, df: pd.DataFrame
    ) -> DatasetMetadata:
        row_count = len(df)
        columns: list[ColumnProfile] = []
        quality_alerts: list[dict[str, Any]] = []

        for col_name in df.columns:
            series = df[col_name]
            null_count = int(series.isna().sum())
            distinct_count = int(series.nunique(dropna=True))
            null_pct = round((null_count / row_count) * 100, 2) if row_count else 0.0
            sem = self._infer_semantic_type(col_name, str(series.dtype), distinct_count, row_count)

            min_val: str | float | None = None
            max_val: str | float | None = None
            non_null = series.dropna()
            if not non_null.empty and sem in ("numeric", "date"):
                if sem == "numeric":
                    min_val = float(non_null.min())
                    max_val = float(non_null.max())
                else:
                    min_val = str(non_null.min())
                    max_val = str(non_null.max())

            samples = [str(v) for v in non_null.unique()[:5]]
            columns.append(
                ColumnProfile(
                    name=col_name,
                    dtype=str(series.dtype),
                    semantic_type=sem,  # type: ignore[arg-type]
                    null_count=null_count,
                    null_pct=null_pct,
                    distinct_count=distinct_count,
                    min_value=min_val,
                    max_value=max_val,
                    sample_values=samples,
                )
            )
            if null_count > 0 and sem == "date":
                quality_alerts.append(
                    {
                        "type": "null_dates",
                        "column": col_name,
                        "affected_rows": null_count,
                        "affected_pct": null_pct,
                        "message": f"Found {null_count:,} null dates ({null_pct}%) in {col_name}.",
                    }
                )

        return DatasetMetadata(
            dataset_id=ds_id,
            name=name,
            source_format=source_format,  # type: ignore[arg-type]
            row_count=row_count,
            column_count=len(columns),
            size_bytes=path.stat().st_size,
            created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
            columns=columns,
            quality_alerts=quality_alerts,
        )

    def list_datasets(self) -> list[DatasetMetadata]:
        return [item.metadata for item in self._datasets.values()]

    def get_path(self, dataset_id: str) -> Path:
        return self._datasets[dataset_id].path

    def get_metadata(self, dataset_id: str | None) -> DatasetMetadata:
        if dataset_id and dataset_id in self._datasets:
            return self._datasets[dataset_id].metadata
        # Default to first registered dataset
        first = next(iter(self._datasets.values()))
        return first.metadata

    def get_date_column(self, metadata: DatasetMetadata) -> str | None:
        for c in metadata.columns:
            if c.semantic_type == "date":
                return c.name
        return None

    def get_numeric_columns(self, metadata: DatasetMetadata) -> list[str]:
        return [c.name for c in metadata.columns if c.semantic_type == "numeric"]

    def get_categorical_columns(self, metadata: DatasetMetadata) -> list[str]:
        return [c.name for c in metadata.columns if c.semantic_type == "categorical"]

    def _build_where_clauses(
        self,
        metadata: DatasetMetadata,
        spec: TransformationSpec,
        filters: dict[str, str] | None = None,
        date_col: str | None = None,
    ) -> list[str]:
        clauses: list[str] = []
        valid_cols = {c.name for c in metadata.columns}

        if date_col and spec.null_date_strategy == "drop":
            clauses.append(f"{_sanitize_ident(date_col)} IS NOT NULL")

        combined_filters = {**spec.active_filters, **(filters or {})}
        for col, val in combined_filters.items():
            if col == "month" and date_col:
                clauses.append(f"STRFTIME(CAST({_sanitize_ident(date_col)} AS DATE), '%Y-%m') = '{val.replace(chr(39), '')}'")
            elif col == "quarter" and date_col:
                # e.g. 2026-Q3
                m = re.match(r"(\d{4})-Q([1-4])", val)
                if m:
                    yr, q = m.group(1), int(m.group(2))
                    start_m = (q - 1) * 3 + 1
                    end_m = q * 3
                    clauses.append(
                        f"EXTRACT(YEAR FROM CAST({_sanitize_ident(date_col)} AS DATE)) = {yr} "
                        f"AND EXTRACT(MONTH FROM CAST({_sanitize_ident(date_col)} AS DATE)) BETWEEN {start_m} AND {end_m}"
                    )
            elif col in valid_cols:
                safe_val = str(val).replace("'", "''")
                clauses.append(f"CAST({_sanitize_ident(col)} AS VARCHAR) = '{safe_val}'")

        for col, excluded in spec.excluded_values.items():
            if not excluded:
                continue
            if col == "month" and date_col:
                vals = ", ".join(f"'{v.replace(chr(39), '')}'" for v in excluded)
                clauses.append(f"STRFTIME(CAST({_sanitize_ident(date_col)} AS DATE), '%Y-%m') NOT IN ({vals})")
            elif col in valid_cols:
                vals = ", ".join(f"'{str(v).replace(chr(39), '')}'" for v in excluded)
                clauses.append(f"CAST({_sanitize_ident(col)} AS VARCHAR) NOT IN ({vals})")

        return clauses

    def execute_aggregation(
        self,
        dataset_id: str,
        group_by: str,
        metric: str,
        agg_fn: str = "SUM",
        spec: TransformationSpec | None = None,
        filters: dict[str, str] | None = None,
        time_grain: str | None = None,
        limit: int = 24,
    ) -> tuple[list[dict[str, Any]], str, int]:
        """Execute a targeted aggregation against the full dataset pointer.

        Returns (rows, sql_query, scanned_row_count).
        """
        meta = self.get_metadata(dataset_id)
        spec = spec or TransformationSpec()
        date_col = self.get_date_column(meta)
        agg_fn_clean = agg_fn.upper() if agg_fn.upper() in ("SUM", "AVG", "COUNT", "MIN", "MAX") else "SUM"

        if self._conn is not None:
            return self._aggregate_duckdb(
                meta, group_by, metric, agg_fn_clean, spec, filters, date_col, time_grain, limit
            )
        return self._aggregate_pandas(
            meta, group_by, metric, agg_fn_clean, spec, filters, date_col, time_grain, limit
        )

    def _aggregate_duckdb(
        self,
        meta: DatasetMetadata,
        group_by: str,
        metric: str,
        agg_fn: str,
        spec: TransformationSpec,
        filters: dict[str, str] | None,
        date_col: str | None,
        time_grain: str | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], str, int]:
        assert self._conn is not None
        view_name = f"v_{meta.dataset_id}"
        metric_ident = _sanitize_ident(metric)
        clauses = self._build_where_clauses(meta, spec, filters, date_col)

        if time_grain and date_col:
            d_ident = _sanitize_ident(date_col)
            if spec.null_date_strategy == "impute":
                date_expr = f"COALESCE(CAST({d_ident} AS DATE), DATE '2026-06-15')"
            else:
                date_expr = f"CAST({d_ident} AS DATE)"
            if time_grain == "quarter":
                dim_expr = f"CASE WHEN {date_expr} IS NULL THEN 'Unknown' ELSE CONCAT(EXTRACT(YEAR FROM {date_expr}), '-Q', EXTRACT(QUARTER FROM {date_expr})) END"
            else:
                dim_expr = f"CASE WHEN {date_expr} IS NULL THEN 'Unknown' ELSE STRFTIME({date_expr}, '%Y-%m') END"
            order_clause = "ORDER BY dimension ASC"
        else:
            g_ident = _sanitize_ident(group_by)
            dim_expr = f"COALESCE(CAST({g_ident} AS VARCHAR), 'Unknown')"
            order_clause = "ORDER BY metric_value DESC"

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT {dim_expr} AS dimension, "
            f"ROUND({agg_fn}({metric_ident}), 2) AS metric_value, "
            f"COUNT(*) AS row_count "
            f"FROM {view_name} "
            f"{where_sql} "
            f"GROUP BY 1 "
            f"{order_clause} "
            f"LIMIT {int(limit)}"
        )
        rows_raw = self._conn.execute(sql).fetchall()
        scanned_sql = f"SELECT COUNT(*) FROM {view_name} {where_sql}"
        scanned = int(self._conn.execute(scanned_sql).fetchone()[0])

        rows = [
            {
                "dimension": str(r[0]),
                "value": float(r[1]) if r[1] is not None else 0.0,
                "row_count": int(r[2]),
            }
            for r in rows_raw
        ]
        return rows, sql, scanned

    def _aggregate_pandas(
        self,
        meta: DatasetMetadata,
        group_by: str,
        metric: str,
        agg_fn: str,
        spec: TransformationSpec,
        filters: dict[str, str] | None,
        date_col: str | None,
        time_grain: str | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], str, int]:
        df = self._df_cache[meta.dataset_id].copy()
        if date_col and date_col in df.columns:
            parsed_dates = pd.to_datetime(df[date_col], errors="coerce")
            if spec.null_date_strategy == "drop":
                df = df[parsed_dates.notna()].copy()
                parsed_dates = parsed_dates[parsed_dates.notna()]
            elif spec.null_date_strategy == "impute":
                parsed_dates = parsed_dates.ffill().bfill()
            df["_parsed_date"] = parsed_dates

        combined_filters = {**spec.active_filters, **(filters or {})}
        for col, val in combined_filters.items():
            if col == "month" and "_parsed_date" in df.columns:
                df = df[df["_parsed_date"].dt.strftime("%Y-%m") == val]
            elif col == "quarter" and "_parsed_date" in df.columns:
                q_series = df["_parsed_date"].dt.year.astype("Int64").astype(str) + "-Q" + df["_parsed_date"].dt.quarter.astype("Int64").astype(str)
                df = df[q_series == val]
            elif col in df.columns:
                df = df[df[col].astype(str) == str(val)]

        for col, excluded in spec.excluded_values.items():
            if not excluded:
                continue
            if col == "month" and "_parsed_date" in df.columns:
                df = df[~df["_parsed_date"].dt.strftime("%Y-%m").isin(excluded)]
            elif col in df.columns:
                df = df[~df[col].astype(str).isin([str(x) for x in excluded])]

        scanned = len(df)
        if time_grain and "_parsed_date" in df.columns:
            if time_grain == "quarter":
                dim_series = df["_parsed_date"].apply(
                    lambda d: "Unknown" if pd.isna(d) else f"{d.year}-Q{(d.month - 1) // 3 + 1}"
                )
            else:
                dim_series = df["_parsed_date"].dt.strftime("%Y-%m").fillna("Unknown")
        else:
            dim_series = df[group_by].fillna("Unknown").astype(str)

        df["_dim"] = dim_series
        agg_map = {"SUM": "sum", "AVG": "mean", "COUNT": "count", "MIN": "min", "MAX": "max"}
        grouped = df.groupby("_dim", dropna=False).agg(
            metric_value=(metric, agg_map.get(agg_fn, "sum")),
            row_count=(metric, "count"),
        ).reset_index()

        if time_grain:
            grouped = grouped.sort_values("_dim", ascending=True)
        else:
            grouped = grouped.sort_values("metric_value", ascending=False)
        grouped = grouped.head(limit)

        rows = [
            {
                "dimension": str(r["_dim"]),
                "value": round(float(r["metric_value"]), 2),
                "row_count": int(r["row_count"]),
            }
            for _, r in grouped.iterrows()
        ]
        sql = f"-- Pandas pointer execution over {meta.dataset_id}\nSELECT {group_by}, {agg_fn}({metric}) FROM {meta.dataset_id} GROUP BY 1 LIMIT {limit};"
        return rows, sql, scanned

    def compute_numeric_correlations(
        self, dataset_id: str, spec: TransformationSpec | None = None
    ) -> list[tuple[str, str, float]]:
        """Compute pairwise Pearson correlations across numeric columns inside the pointer store."""
        meta = self.get_metadata(dataset_id)
        num_cols = self.get_numeric_columns(meta)
        if len(num_cols) < 2:
            return []

        results: list[tuple[str, str, float]] = []
        if self._conn is not None:
            view_name = f"v_{meta.dataset_id}"
            for i in range(len(num_cols)):
                for j in range(i + 1, len(num_cols)):
                    a, b = num_cols[i], num_cols[j]
                    r_val = self._conn.execute(
                        f"SELECT CORR({_sanitize_ident(a)}, {_sanitize_ident(b)}) FROM {view_name}"
                    ).fetchone()[0]
                    if r_val is not None and not np.isnan(r_val):
                        results.append((a, b, round(float(r_val), 3)))
        else:
            df = self._df_cache[meta.dataset_id][num_cols].dropna()
            corr_df = df.corr()
            for i in range(len(num_cols)):
                for j in range(i + 1, len(num_cols)):
                    a, b = num_cols[i], num_cols[j]
                    r_val = corr_df.loc[a, b]
                    if pd.notna(r_val):
                        results.append((a, b, round(float(r_val), 3)))

        results.sort(key=lambda item: abs(item[2]), reverse=True)
        return results
