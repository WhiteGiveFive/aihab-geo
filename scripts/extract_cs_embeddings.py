#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path
from typing import Optional

import pandas as pd

try:
    from grid_utils import LEGACY_CELL_SIZE_M, build_embedding_key, format_resolution_label
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.grid_utils import LEGACY_CELL_SIZE_M, build_embedding_key, format_resolution_label


LEGACY_REQUIRED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "OS_2_FIG_10KM",
]
CANONICAL_REQUIRED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "grid_sw_easting_m",
    "grid_sw_northing_m",
    "grid_cell_size_m",
]
CANONICAL_OPTIONAL_COLUMNS = ["grid_ref"]

BAND_COLUMNS = [f"A{i:02d}" for i in range(64)]
INTERNAL_CACHE_COLUMNS = [
    "embedding_key",
    "year",
    "year_source",
    "grid_ref",
    "grid_sw_easting_m",
    "grid_sw_northing_m",
    "grid_cell_size_m",
    "cell_area_km2",
    *BAND_COLUMNS,
    "status",
    "error_message",
    "extracted_at_utc",
]
LEGACY_CACHE_COLUMNS = [
    "embedding_key",
    "year",
    "year_source",
    "OS_2_FIG_10KM",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "sw_easting_m",
    "sw_northing_m",
    "cell_size_m",
    "area_km2",
    *BAND_COLUMNS,
    "status",
    "error_message",
    "extracted_at_utc",
]
CANONICAL_CACHE_COLUMNS = [
    "embedding_key",
    "year",
    "year_source",
    "grid_ref",
    "grid_sw_easting_m",
    "grid_sw_northing_m",
    "grid_cell_size_m",
    "cell_area_km2",
    *BAND_COLUMNS,
    "status",
    "error_message",
    "extracted_at_utc",
]

YEAR_DATE8_PATTERN = re.compile(r"-(20\d{2})(\d{2})(\d{2})-")
YEAR_TOKEN_PATTERN = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
DEFAULT_MIN_YEAR = 2018
DEFAULT_MAX_YEAR = 2026
DEFAULT_MAX_PIXELS = 10_000_000_000_000


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Extract annual Google satellite embeddings for CS photos using British National Grid cells, "
            "and cache per (year, resolution, grid) to avoid recomputation."
        )
    )
    parser.add_argument(
        "--input-csv",
        type=Path,
        default=Path("cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv"),
        help="Input CSV with mapped file/grid columns.",
    )
    parser.add_argument(
        "--input-schema",
        choices=["auto", "legacy10km", "canonical"],
        default="auto",
        help="Input schema for the joined CSV (default: auto).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("cs_geo_reference"),
        help="Output directory for parquet and manifest/report files.",
    )
    parser.add_argument(
        "--project-id",
        required=True,
        help="Google Cloud project ID used to initialize Earth Engine.",
    )
    parser.add_argument(
        "--dataset-id",
        default="GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL",
        help="Earth Engine dataset ID for embeddings.",
    )
    parser.add_argument(
        "--scale",
        type=int,
        default=10,
        help="ReduceRegion scale in meters (default: 10).",
    )
    parser.add_argument(
        "--tile-scale",
        type=int,
        default=4,
        help="ReduceRegion tileScale for memory tuning (default: 4).",
    )
    parser.add_argument(
        "--max-pixels",
        type=int,
        default=DEFAULT_MAX_PIXELS,
        help=f"ReduceRegion maxPixels cap (default: {DEFAULT_MAX_PIXELS:,}).",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Recompute all keys instead of skipping cache rows with status=ok.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of unique (year, grid) keys to compute.",
    )
    return parser.parse_args()


def extract_year(file_name: str, min_year: int = DEFAULT_MIN_YEAR, max_year: int = DEFAULT_MAX_YEAR) -> tuple[Optional[int], str]:
    match_date8 = YEAR_DATE8_PATTERN.search(file_name)
    if match_date8:
        year = int(match_date8.group(1))
        if min_year <= year <= max_year:
            return year, "date8"

    token_years = [int(m.group(1)) for m in YEAR_TOKEN_PATTERN.finditer(file_name)]
    token_years = [year for year in token_years if min_year <= year <= max_year]
    if token_years:
        return token_years[-1], "token_last"

    return None, "none"


def ensure_required_columns(df: pd.DataFrame, required: list[str], name: str) -> None:
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"{name} is missing required columns: {missing}")


def ensure_parquet_support() -> None:
    try:
        import pyarrow  # noqa: F401
    except ImportError as err:
        raise RuntimeError(
            "Parquet support is required but pyarrow is not installed. "
            "Install with: pip install pyarrow"
        ) from err


def load_raw_input_df(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")
    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [str(col).strip() for col in df.columns]
    return df


def detect_input_schema(df: pd.DataFrame, requested_schema: str) -> str:
    has_legacy = set(LEGACY_REQUIRED_COLUMNS).issubset(df.columns)
    has_canonical = set(CANONICAL_REQUIRED_COLUMNS).issubset(df.columns)

    if requested_schema == "legacy10km":
        if not has_legacy:
            raise ValueError(f"Input CSV does not match legacy10km schema; required columns: {LEGACY_REQUIRED_COLUMNS}")
        return "legacy10km"

    if requested_schema == "canonical":
        if not has_canonical:
            raise ValueError(f"Input CSV does not match canonical schema; required columns: {CANONICAL_REQUIRED_COLUMNS}")
        return "canonical"

    if has_legacy and has_canonical:
        raise ValueError(
            "Could not auto-detect input schema because the CSV matches both legacy10km and canonical columns. "
            "Pass --input-schema explicitly."
        )
    if has_legacy:
        return "legacy10km"
    if has_canonical:
        return "canonical"
    raise ValueError(
        "Could not auto-detect input schema. "
        f"Legacy columns: {LEGACY_REQUIRED_COLUMNS}; canonical columns: {CANONICAL_REQUIRED_COLUMNS}"
    )


def coerce_nonnegative_int_series(series: pd.Series, column_name: str) -> pd.Series:
    values: list[int] = []
    for idx, raw_value in series.items():
        try:
            value = int(float(str(raw_value).strip()))
        except ValueError as err:
            raise ValueError(f"Column {column_name} contains a non-numeric value at row {idx + 2}: {raw_value!r}") from err
        if value < 0:
            raise ValueError(f"Column {column_name} contains a negative value at row {idx + 2}: {raw_value!r}")
        values.append(value)
    return pd.Series(values, index=series.index, dtype="int64")


def coerce_positive_int_series(series: pd.Series, column_name: str) -> pd.Series:
    values = coerce_nonnegative_int_series(series=series, column_name=column_name)
    if (values <= 0).any():
        bad_index = int(values[values <= 0].index[0]) + 2
        bad_value = series.loc[values[values <= 0].index[0]]
        raise ValueError(f"Column {column_name} must contain positive integers. Bad value at row {bad_index}: {bad_value!r}")
    return values


def normalize_input_df(path: Path, requested_schema: str) -> tuple[pd.DataFrame, str, str, bool]:
    raw_df = load_raw_input_df(path)
    schema = detect_input_schema(raw_df, requested_schema=requested_schema)

    if schema == "legacy10km":
        ensure_required_columns(raw_df, LEGACY_REQUIRED_COLUMNS, "Input CSV")
        work = raw_df[LEGACY_REQUIRED_COLUMNS].copy()
        for col in LEGACY_REQUIRED_COLUMNS:
            work[col] = work[col].astype(str).str.strip()
        work["grid_ref"] = work["OS_2_FIG_10KM"].astype(str).str.strip()
        work["grid_sw_easting_m"] = coerce_nonnegative_int_series(work["E_2_FIG_10KM"], "E_2_FIG_10KM")
        work["grid_sw_northing_m"] = coerce_nonnegative_int_series(work["N_2_FIG_10KM"], "N_2_FIG_10KM")
        work["grid_cell_size_m"] = LEGACY_CELL_SIZE_M
        use_legacy_outputs = True
    else:
        required = CANONICAL_REQUIRED_COLUMNS.copy()
        ensure_required_columns(raw_df, required, "Input CSV")
        work = raw_df[required + [col for col in CANONICAL_OPTIONAL_COLUMNS if col in raw_df.columns]].copy()
        for col in required:
            work[col] = work[col].astype(str).str.strip()
        if "grid_ref" not in work.columns:
            work["grid_ref"] = ""
        work["grid_ref"] = work["grid_ref"].astype(str).str.strip()
        work["grid_sw_easting_m"] = coerce_nonnegative_int_series(work["grid_sw_easting_m"], "grid_sw_easting_m")
        work["grid_sw_northing_m"] = coerce_nonnegative_int_series(work["grid_sw_northing_m"], "grid_sw_northing_m")
        work["grid_cell_size_m"] = coerce_positive_int_series(work["grid_cell_size_m"], "grid_cell_size_m")
        unique_sizes = sorted(work["grid_cell_size_m"].astype(int).unique().tolist())
        if len(unique_sizes) != 1:
            raise ValueError(
                "Canonical input CSV must contain exactly one grid_cell_size_m value per file. "
                f"Found values: {unique_sizes}"
            )
        use_legacy_outputs = False

    normalized = pd.DataFrame(
        {
            "file": work["file"].astype(str).str.strip(),
            "ID": work["ID"].astype(str).str.strip(),
            "BH_PLOT_DESC": work["BH_PLOT_DESC"].astype(str).str.strip(),
            "REP_ID": work["REP_ID"].astype(str).str.strip(),
            "grid_ref": work["grid_ref"].astype(str).str.strip(),
            "grid_sw_easting_m": work["grid_sw_easting_m"].astype(int),
            "grid_sw_northing_m": work["grid_sw_northing_m"].astype(int),
            "grid_cell_size_m": work["grid_cell_size_m"].astype(int),
        }
    )
    resolution_label = format_resolution_label(int(normalized["grid_cell_size_m"].iloc[0]))
    return normalized, schema, resolution_label, use_legacy_outputs


def prepare_year_split(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    years: list[Optional[int]] = []
    sources: list[str] = []

    for file_name in df["file"]:
        year, source = extract_year(file_name)
        years.append(year)
        sources.append(source)

    work = df.copy()
    work["year"] = years
    work["year_source"] = sources

    unresolved = work[work["year"].isna()].copy()
    resolved = work[~work["year"].isna()].copy()
    resolved["year"] = resolved["year"].astype(int)
    resolved["embedding_key"] = resolved.apply(
        lambda row: build_embedding_key(
            year=int(row["year"]),
            cell_size_m=int(row["grid_cell_size_m"]),
            easting_m=int(row["grid_sw_easting_m"]),
            northing_m=int(row["grid_sw_northing_m"]),
        ),
        axis=1,
    )

    return resolved, unresolved


def build_unresolved_report(unresolved_df: pd.DataFrame, use_legacy_outputs: bool) -> pd.DataFrame:
    report = unresolved_df.copy()
    report["reason"] = "Could not parse year from filename using date8/token_last rules"

    if use_legacy_outputs:
        legacy_report = report.rename(
            columns={
                "grid_ref": "OS_2_FIG_10KM",
                "grid_sw_easting_m": "E_2_FIG_10KM",
                "grid_sw_northing_m": "N_2_FIG_10KM",
            }
        )
        return legacy_report[
            [
                "file",
                "ID",
                "BH_PLOT_DESC",
                "REP_ID",
                "OS_2_FIG_10KM",
                "E_2_FIG_10KM",
                "N_2_FIG_10KM",
                "reason",
            ]
        ].copy()

    return report[
        [
            "file",
            "ID",
            "BH_PLOT_DESC",
            "REP_ID",
            "grid_ref",
            "grid_sw_easting_m",
            "grid_sw_northing_m",
            "grid_cell_size_m",
            "reason",
        ]
    ].copy()


def build_extraction_units(resolved_df: pd.DataFrame) -> pd.DataFrame:
    source_order = {"date8": 0, "token_last": 1}
    dedup = resolved_df.copy()
    dedup["__source_rank"] = dedup["year_source"].map(source_order).fillna(99).astype(int)

    units = (
        dedup.sort_values(["embedding_key", "__source_rank"])
        .drop_duplicates("embedding_key", keep="first")
        [
            [
                "embedding_key",
                "year",
                "year_source",
                "grid_ref",
                "grid_sw_easting_m",
                "grid_sw_northing_m",
                "grid_cell_size_m",
            ]
        ]
        .reset_index(drop=True)
    )

    return units


def empty_internal_cache_df() -> pd.DataFrame:
    return pd.DataFrame(columns=INTERNAL_CACHE_COLUMNS)


def legacy_cache_to_internal(cache_df: pd.DataFrame) -> pd.DataFrame:
    work = cache_df.copy()
    ensure_required_columns(work, LEGACY_CACHE_COLUMNS, "Legacy cache parquet")
    for col in LEGACY_CACHE_COLUMNS:
        if col not in work.columns:
            work[col] = None

    work["year"] = pd.to_numeric(work["year"], errors="coerce").fillna(-1).astype(int)
    if "cell_size_m" in work.columns:
        cell_sizes = pd.to_numeric(work["cell_size_m"], errors="coerce").fillna(LEGACY_CELL_SIZE_M).astype(int)
    else:
        cell_sizes = pd.Series([LEGACY_CELL_SIZE_M] * len(work), index=work.index, dtype="int64")

    eastings = pd.to_numeric(work["E_2_FIG_10KM"], errors="coerce").fillna(0).astype(int)
    northings = pd.to_numeric(work["N_2_FIG_10KM"], errors="coerce").fillna(0).astype(int)

    internal = pd.DataFrame(
        {
            "embedding_key": [
                build_embedding_key(year=year, cell_size_m=cell_size, easting_m=easting, northing_m=northing)
                for year, cell_size, easting, northing in zip(
                    work["year"].tolist(),
                    cell_sizes.tolist(),
                    eastings.tolist(),
                    northings.tolist(),
                )
            ],
            "year": work["year"].astype(int),
            "year_source": work["year_source"].astype(str),
            "grid_ref": work["OS_2_FIG_10KM"].astype(str),
            "grid_sw_easting_m": eastings,
            "grid_sw_northing_m": northings,
            "grid_cell_size_m": cell_sizes,
            "cell_area_km2": pd.to_numeric(work["area_km2"], errors="coerce")
            .fillna((cell_sizes.astype(float) * cell_sizes.astype(float)) / 1_000_000.0)
            .astype(float),
            "status": work["status"].astype(str),
            "error_message": work["error_message"].astype(str),
            "extracted_at_utc": work["extracted_at_utc"].astype(str),
        }
    )
    for band in BAND_COLUMNS:
        internal[band] = work[band] if band in work.columns else None
    return internal[INTERNAL_CACHE_COLUMNS].copy()


def canonical_cache_to_internal(cache_df: pd.DataFrame) -> pd.DataFrame:
    work = cache_df.copy()
    ensure_required_columns(work, CANONICAL_CACHE_COLUMNS, "Canonical cache parquet")
    for col in CANONICAL_CACHE_COLUMNS:
        if col not in work.columns:
            work[col] = None

    work["year"] = pd.to_numeric(work["year"], errors="coerce").fillna(-1).astype(int)
    work["grid_sw_easting_m"] = pd.to_numeric(work["grid_sw_easting_m"], errors="coerce").fillna(0).astype(int)
    work["grid_sw_northing_m"] = pd.to_numeric(work["grid_sw_northing_m"], errors="coerce").fillna(0).astype(int)
    work["grid_cell_size_m"] = pd.to_numeric(work["grid_cell_size_m"], errors="coerce").fillna(0).astype(int)

    work["embedding_key"] = [
        build_embedding_key(year=year, cell_size_m=cell_size, easting_m=easting, northing_m=northing)
        for year, cell_size, easting, northing in zip(
            work["year"].tolist(),
            work["grid_cell_size_m"].tolist(),
            work["grid_sw_easting_m"].tolist(),
            work["grid_sw_northing_m"].tolist(),
        )
    ]
    return work[INTERNAL_CACHE_COLUMNS].copy()


def load_existing_cache(path: Path, use_legacy_outputs: bool) -> pd.DataFrame:
    if not path.exists():
        return empty_internal_cache_df()
    cache_df = pd.read_parquet(path)
    if use_legacy_outputs:
        return legacy_cache_to_internal(cache_df)
    return canonical_cache_to_internal(cache_df)


def initialize_ee(project_id: str):
    try:
        import ee
    except ImportError as err:
        raise RuntimeError(
            "earthengine-api is required but not installed. Install with: pip install earthengine-api"
        ) from err

    try:
        ee.Initialize(project=project_id)
    except Exception:
        ee.Authenticate()
        ee.Initialize(project=project_id)

    return ee


def build_annual_image_map(ee, dataset_id: str, years: list[int]):
    image_collection = ee.ImageCollection(dataset_id)
    image_map = {}
    for year in years:
        start = ee.Date.fromYMD(int(year), 1, 1)
        end = start.advance(1, "year")
        image_map[year] = image_collection.filterDate(start, end).mosaic()
    return image_map


def build_grid_bounds(easting_m: int, northing_m: int, cell_size_m: int) -> list[int]:
    return [easting_m, northing_m, easting_m + cell_size_m, northing_m + cell_size_m]


def compute_embedding_row(
    ee,
    image,
    unit_row: pd.Series,
    scale: int,
    tile_scale: int,
    max_pixels: int,
    extracted_at_utc: str,
) -> dict[str, object]:
    easting = int(unit_row["grid_sw_easting_m"])
    northing = int(unit_row["grid_sw_northing_m"])
    cell_size_m = int(unit_row["grid_cell_size_m"])
    geometry = ee.Geometry.Rectangle(
        build_grid_bounds(easting_m=easting, northing_m=northing, cell_size_m=cell_size_m),
        proj="EPSG:27700",
        geodesic=False,
    )

    reduced = image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=geometry,
        scale=scale,
        crs="EPSG:27700",
        maxPixels=max_pixels,
        tileScale=tile_scale,
    ).getInfo()

    row: dict[str, object] = {
        "embedding_key": unit_row["embedding_key"],
        "year": int(unit_row["year"]),
        "year_source": unit_row["year_source"],
        "grid_ref": unit_row["grid_ref"],
        "grid_sw_easting_m": easting,
        "grid_sw_northing_m": northing,
        "grid_cell_size_m": cell_size_m,
        "cell_area_km2": float(cell_size_m * cell_size_m) / 1_000_000.0,
        "status": "ok",
        "error_message": "",
        "extracted_at_utc": extracted_at_utc,
    }

    for band in BAND_COLUMNS:
        row[band] = reduced.get(band) if isinstance(reduced, dict) else None

    if all(row[band] is None for band in BAND_COLUMNS):
        row["status"] = "error"
        row["error_message"] = "No embedding values returned for AOI (all A00..A63 are null)"

    return row


def compute_embeddings(
    units_to_compute_df: pd.DataFrame,
    project_id: str,
    dataset_id: str,
    scale: int,
    tile_scale: int,
    max_pixels: int,
) -> pd.DataFrame:
    if units_to_compute_df.empty:
        return empty_internal_cache_df()

    ee = initialize_ee(project_id=project_id)

    years = sorted(units_to_compute_df["year"].astype(int).unique().tolist())
    image_map = build_annual_image_map(ee=ee, dataset_id=dataset_id, years=years)
    extracted_at_utc = dt.datetime.now(dt.timezone.utc).isoformat()

    rows: list[dict[str, object]] = []
    total = len(units_to_compute_df)

    for _, unit_row in units_to_compute_df.iterrows():
        year = int(unit_row["year"])
        image = image_map[year]
        try:
            row = compute_embedding_row(
                ee=ee,
                image=image,
                unit_row=unit_row,
                scale=scale,
                tile_scale=tile_scale,
                max_pixels=max_pixels,
                extracted_at_utc=extracted_at_utc,
            )
        except Exception as err:  # noqa: BLE001
            row = {
                "embedding_key": unit_row["embedding_key"],
                "year": int(unit_row["year"]),
                "year_source": unit_row["year_source"],
                "grid_ref": unit_row["grid_ref"],
                "grid_sw_easting_m": int(unit_row["grid_sw_easting_m"]),
                "grid_sw_northing_m": int(unit_row["grid_sw_northing_m"]),
                "grid_cell_size_m": int(unit_row["grid_cell_size_m"]),
                "cell_area_km2": float(int(unit_row["grid_cell_size_m"]) * int(unit_row["grid_cell_size_m"])) / 1_000_000.0,
                "status": "error",
                "error_message": str(err),
                "extracted_at_utc": extracted_at_utc,
            }
            for band in BAND_COLUMNS:
                row[band] = None

        rows.append(row)
        done = len(rows)
        if done == 1 or done % 25 == 0 or done == total:
            print(f"[extract] computed {done}/{total}")

    result = pd.DataFrame(rows)
    for col in INTERNAL_CACHE_COLUMNS:
        if col not in result.columns:
            result[col] = None
    return result[INTERNAL_CACHE_COLUMNS].copy()


def merge_cache(existing_df: pd.DataFrame, newly_computed_df: pd.DataFrame) -> pd.DataFrame:
    if existing_df.empty and newly_computed_df.empty:
        return empty_internal_cache_df()
    if existing_df.empty:
        merged = newly_computed_df.copy()
    elif newly_computed_df.empty:
        merged = existing_df.copy()
    else:
        recomputed_keys = set(newly_computed_df["embedding_key"].astype(str).tolist())
        keep_existing = existing_df[~existing_df["embedding_key"].astype(str).isin(recomputed_keys)].copy()
        merged = pd.concat([keep_existing, newly_computed_df], ignore_index=True)

    merged = merged[INTERNAL_CACHE_COLUMNS].copy()
    merged = merged.drop_duplicates(subset=["embedding_key"], keep="last").reset_index(drop=True)
    return merged


def validate_outputs(
    resolved_df: pd.DataFrame,
    unresolved_report_df: pd.DataFrame,
    mapping_df: pd.DataFrame,
    embeddings_per_file_df: pd.DataFrame,
) -> None:
    if len(mapping_df) != len(resolved_df):
        raise RuntimeError(
            f"Join integrity check failed: mapping rows ({len(mapping_df)}) != resolved rows ({len(resolved_df)})"
        )

    if len(embeddings_per_file_df) != len(resolved_df):
        raise RuntimeError(
            "Embeddings-per-file row count mismatch with resolved rows: "
            f"{len(embeddings_per_file_df)} != {len(resolved_df)}"
        )

    expected_total = len(resolved_df) + len(unresolved_report_df)
    if expected_total <= 0:
        raise RuntimeError("No rows were processed from input.")


def internal_cache_to_legacy(cache_df: pd.DataFrame) -> pd.DataFrame:
    legacy = pd.DataFrame(
        {
            "embedding_key": cache_df["embedding_key"],
            "year": cache_df["year"],
            "year_source": cache_df["year_source"],
            "OS_2_FIG_10KM": cache_df["grid_ref"],
            "E_2_FIG_10KM": cache_df["grid_sw_easting_m"],
            "N_2_FIG_10KM": cache_df["grid_sw_northing_m"],
            "sw_easting_m": cache_df["grid_sw_easting_m"],
            "sw_northing_m": cache_df["grid_sw_northing_m"],
            "cell_size_m": cache_df["grid_cell_size_m"],
            "area_km2": cache_df["cell_area_km2"],
            "status": cache_df["status"],
            "error_message": cache_df["error_message"],
            "extracted_at_utc": cache_df["extracted_at_utc"],
        }
    )
    for band in BAND_COLUMNS:
        legacy[band] = cache_df[band]
    return legacy[LEGACY_CACHE_COLUMNS].copy()


def internal_cache_to_canonical(cache_df: pd.DataFrame) -> pd.DataFrame:
    canonical = cache_df.copy()
    return canonical[CANONICAL_CACHE_COLUMNS].copy()


def build_output_paths(output_dir: Path, use_legacy_outputs: bool, resolution_label: str) -> dict[str, Path]:
    if use_legacy_outputs:
        return {
            "cache_parquet": output_dir / "embeddings_cache_year_grid_10km.parquet",
            "cache_manifest_csv": output_dir / "embeddings_cache_year_grid_10km_manifest.csv",
            "file_mapping_parquet": output_dir / "CS_Xplots_file_to_embedding_key.parquet",
            "file_embeddings_parquet": output_dir / "CS_Xplots_embeddings_per_file.parquet",
            "file_manifest_csv": output_dir / "CS_Xplots_embeddings_per_file_manifest.csv",
            "unresolved_report_csv": output_dir / "CS_Xplots_unresolved_year_report.csv",
        }

    return {
        "cache_parquet": output_dir / f"embeddings_cache_year_grid_{resolution_label}.parquet",
        "cache_manifest_csv": output_dir / f"embeddings_cache_year_grid_{resolution_label}_manifest.csv",
        "file_mapping_parquet": output_dir / f"CS_Xplots_file_to_embedding_key_{resolution_label}.parquet",
        "file_embeddings_parquet": output_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}.parquet",
        "file_manifest_csv": output_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_manifest.csv",
        "unresolved_report_csv": output_dir / f"CS_Xplots_unresolved_year_report_{resolution_label}.csv",
    }


def build_output_tables(
    resolved_df: pd.DataFrame,
    cache_df: pd.DataFrame,
    use_legacy_outputs: bool,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    if use_legacy_outputs:
        cache_output_df = internal_cache_to_legacy(cache_df)
        cache_manifest_df = cache_output_df[
            ["embedding_key", "year", "OS_2_FIG_10KM", "status", "error_message"]
        ].copy()
        mapping_columns = [
            "file",
            "ID",
            "BH_PLOT_DESC",
            "REP_ID",
            "grid_ref",
            "grid_sw_easting_m",
            "grid_sw_northing_m",
            "year",
            "year_source",
            "embedding_key",
        ]
        file_mapping_df = resolved_df[mapping_columns].rename(
            columns={
                "grid_ref": "OS_2_FIG_10KM",
                "grid_sw_easting_m": "E_2_FIG_10KM",
                "grid_sw_northing_m": "N_2_FIG_10KM",
            }
        )[
            [
                "file",
                "ID",
                "BH_PLOT_DESC",
                "REP_ID",
                "OS_2_FIG_10KM",
                "E_2_FIG_10KM",
                "N_2_FIG_10KM",
                "year",
                "year_source",
                "embedding_key",
            ]
        ].copy()
        cache_join_cols = ["embedding_key", "status", *BAND_COLUMNS]
        merged_file_df = file_mapping_df.merge(cache_output_df[cache_join_cols], on="embedding_key", how="left")
        file_embeddings_df = merged_file_df[
            [
                "file",
                "ID",
                "BH_PLOT_DESC",
                "REP_ID",
                "OS_2_FIG_10KM",
                "E_2_FIG_10KM",
                "N_2_FIG_10KM",
                "year",
                "year_source",
                "embedding_key",
                *BAND_COLUMNS,
            ]
        ].copy()
        file_manifest_df = merged_file_df[["file", "embedding_key", "year", "status"]].copy()
        return cache_output_df, cache_manifest_df, file_mapping_df, file_embeddings_df, file_manifest_df

    cache_output_df = internal_cache_to_canonical(cache_df)
    cache_manifest_df = cache_output_df[
        [
            "embedding_key",
            "year",
            "grid_ref",
            "grid_sw_easting_m",
            "grid_sw_northing_m",
            "grid_cell_size_m",
            "status",
            "error_message",
        ]
    ].copy()
    mapping_columns = [
        "file",
        "ID",
        "BH_PLOT_DESC",
        "REP_ID",
        "grid_ref",
        "grid_sw_easting_m",
        "grid_sw_northing_m",
        "grid_cell_size_m",
        "year",
        "year_source",
        "embedding_key",
    ]
    file_mapping_df = resolved_df[mapping_columns].copy()
    cache_join_cols = ["embedding_key", "status", *BAND_COLUMNS]
    merged_file_df = file_mapping_df.merge(cache_output_df[cache_join_cols], on="embedding_key", how="left")
    file_embeddings_df = merged_file_df[mapping_columns + BAND_COLUMNS].copy()
    file_manifest_df = merged_file_df[["file", "embedding_key", "year", "status"]].copy()
    return cache_output_df, cache_manifest_df, file_mapping_df, file_embeddings_df, file_manifest_df


def main() -> None:
    args = parse_args()
    ensure_parquet_support()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    normalized_input_df, detected_schema, resolution_label, use_legacy_outputs = normalize_input_df(
        path=args.input_csv.resolve(),
        requested_schema=args.input_schema,
    )
    resolved_df, unresolved_df = prepare_year_split(normalized_input_df)
    unresolved_report_df = build_unresolved_report(unresolved_df, use_legacy_outputs=use_legacy_outputs)

    resolved_df = resolved_df.copy()
    resolved_df["embedding_key"] = resolved_df["embedding_key"].astype(str)

    extraction_units_df = build_extraction_units(resolved_df)
    extraction_units_df["embedding_key"] = extraction_units_df["embedding_key"].astype(str)

    output_paths = build_output_paths(
        output_dir=output_dir,
        use_legacy_outputs=use_legacy_outputs,
        resolution_label=resolution_label,
    )

    existing_cache_df = load_existing_cache(output_paths["cache_parquet"], use_legacy_outputs=use_legacy_outputs)

    pending_units_df = extraction_units_df.copy()
    if not args.force_refresh and not existing_cache_df.empty:
        ok_keys = set(
            existing_cache_df.loc[existing_cache_df["status"].astype(str).str.lower() == "ok", "embedding_key"]
            .astype(str)
            .tolist()
        )
        pending_units_df = pending_units_df[~pending_units_df["embedding_key"].isin(ok_keys)].copy()

    if args.limit is not None:
        if args.limit <= 0:
            raise ValueError("--limit must be a positive integer when provided.")
        pending_units_df = pending_units_df.head(args.limit).copy()

    print(f"[input] schema: {detected_schema}")
    print(f"[input] resolution label: {resolution_label}")
    print(f"[input] rows total: {len(normalized_input_df)}")
    print(f"[input] rows resolved year: {len(resolved_df)}")
    print(f"[input] rows unresolved year: {len(unresolved_df)}")
    print(f"[keys] unique (year,resolution,grid) total: {len(extraction_units_df)}")
    print(f"[keys] pending compute: {len(pending_units_df)}")

    newly_computed_df = compute_embeddings(
        units_to_compute_df=pending_units_df,
        project_id=args.project_id,
        dataset_id=args.dataset_id,
        scale=args.scale,
        tile_scale=args.tile_scale,
        max_pixels=args.max_pixels,
    )

    cache_df = merge_cache(existing_df=existing_cache_df, newly_computed_df=newly_computed_df)
    (
        cache_output_df,
        cache_manifest_df,
        file_mapping_df,
        file_embeddings_df,
        file_manifest_df,
    ) = build_output_tables(resolved_df=resolved_df, cache_df=cache_df, use_legacy_outputs=use_legacy_outputs)

    cache_output_df.to_parquet(output_paths["cache_parquet"], index=False)
    cache_manifest_df.to_csv(output_paths["cache_manifest_csv"], index=False)
    file_mapping_df.to_parquet(output_paths["file_mapping_parquet"], index=False)
    file_embeddings_df.to_parquet(output_paths["file_embeddings_parquet"], index=False)
    file_manifest_df.to_csv(output_paths["file_manifest_csv"], index=False)
    unresolved_report_df.to_csv(output_paths["unresolved_report_csv"], index=False)

    validate_outputs(
        resolved_df=resolved_df,
        unresolved_report_df=unresolved_report_df,
        mapping_df=file_mapping_df,
        embeddings_per_file_df=file_embeddings_df,
    )

    ok_count = int((cache_df["status"].astype(str).str.lower() == "ok").sum())
    err_count = int((cache_df["status"].astype(str).str.lower() == "error").sum())

    print("[output] wrote:")
    print(f"  - {output_paths['cache_parquet']}")
    print(f"  - {output_paths['cache_manifest_csv']}")
    print(f"  - {output_paths['file_mapping_parquet']}")
    print(f"  - {output_paths['file_embeddings_parquet']}")
    print(f"  - {output_paths['file_manifest_csv']}")
    print(f"  - {output_paths['unresolved_report_csv']}")
    print("[summary]")
    print(f"  - cache rows: {len(cache_output_df)} (ok={ok_count}, error={err_count})")
    print(f"  - file->key rows: {len(file_mapping_df)}")
    print(f"  - file embeddings rows: {len(file_embeddings_df)}")
    print(f"  - unresolved-year rows: {len(unresolved_report_df)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
