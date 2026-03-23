#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path
from typing import Optional

import pandas as pd


REQUIRED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "OS_2_FIG_10KM",
]

BAND_COLUMNS = [f"A{i:02d}" for i in range(64)]
CACHE_COLUMNS = [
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

YEAR_DATE8_PATTERN = re.compile(r"-(20\d{2})(\d{2})(\d{2})-")
YEAR_TOKEN_PATTERN = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
DEFAULT_MIN_YEAR = 2018
DEFAULT_MAX_YEAR = 2026
CELL_SIZE_M = 10_000
CELL_AREA_KM2 = float(CELL_SIZE_M * CELL_SIZE_M) / 1_000_000.0
DEFAULT_MAX_PIXELS = 10_000_000_000_000


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Extract annual Google satellite embeddings for CS photos using 10km OS grid squares, "
            "and cache per (year, grid) to avoid recomputation."
        )
    )
    parser.add_argument(
        "--input-csv",
        type=Path,
        default=Path("cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv"),
        help="Input CSV with mapped file/grid columns.",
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


def ensure_required_columns(df: pd.DataFrame, required: list[str]) -> None:
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"Input CSV missing required columns: {missing}")


def ensure_parquet_support() -> None:
    try:
        import pyarrow  # noqa: F401
    except ImportError as err:
        raise RuntimeError(
            "Parquet support is required but pyarrow is not installed. "
            "Install with: pip install pyarrow"
        ) from err


def load_input_df(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")
    df = pd.read_csv(path, dtype=str).fillna("")
    ensure_required_columns(df, REQUIRED_COLUMNS)
    for col in REQUIRED_COLUMNS:
        df[col] = df[col].astype(str).str.strip()
    return df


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
    resolved["embedding_key"] = (
        resolved["year"].astype(str)
        + "|"
        + resolved["E_2_FIG_10KM"].astype(str)
        + "|"
        + resolved["N_2_FIG_10KM"].astype(str)
    )

    return resolved, unresolved


def build_unresolved_report(unresolved_df: pd.DataFrame) -> pd.DataFrame:
    cols = [
        "file",
        "ID",
        "BH_PLOT_DESC",
        "REP_ID",
        "OS_2_FIG_10KM",
        "E_2_FIG_10KM",
        "N_2_FIG_10KM",
    ]
    report = unresolved_df[cols].copy()
    report["reason"] = "Could not parse year from filename using date8/token_last rules"
    return report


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
                "OS_2_FIG_10KM",
                "E_2_FIG_10KM",
                "N_2_FIG_10KM",
            ]
        ]
        .reset_index(drop=True)
    )

    return units


def empty_cache_df() -> pd.DataFrame:
    return pd.DataFrame(columns=CACHE_COLUMNS)


def load_existing_cache(path: Path) -> pd.DataFrame:
    if not path.exists():
        return empty_cache_df()
    cache_df = pd.read_parquet(path)
    for col in CACHE_COLUMNS:
        if col not in cache_df.columns:
            cache_df[col] = None
    cache_df = cache_df[CACHE_COLUMNS].copy()
    cache_df["embedding_key"] = cache_df["embedding_key"].astype(str)
    return cache_df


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


def compute_embedding_row(
    ee,
    image,
    unit_row: pd.Series,
    scale: int,
    tile_scale: int,
    max_pixels: int,
    extracted_at_utc: str,
) -> dict[str, object]:
    easting = int(float(unit_row["E_2_FIG_10KM"]))
    northing = int(float(unit_row["N_2_FIG_10KM"]))
    geometry = ee.Geometry.Rectangle(
        [easting, northing, easting + CELL_SIZE_M, northing + CELL_SIZE_M],
        proj="EPSG:27700",
        geodesic=False,
    )

    reduced = image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=geometry,
        scale=scale,
        maxPixels=max_pixels,
        tileScale=tile_scale,
    ).getInfo()

    row: dict[str, object] = {
        "embedding_key": unit_row["embedding_key"],
        "year": int(unit_row["year"]),
        "year_source": unit_row["year_source"],
        "OS_2_FIG_10KM": unit_row["OS_2_FIG_10KM"],
        "E_2_FIG_10KM": unit_row["E_2_FIG_10KM"],
        "N_2_FIG_10KM": unit_row["N_2_FIG_10KM"],
        "sw_easting_m": easting,
        "sw_northing_m": northing,
        "cell_size_m": CELL_SIZE_M,
        "area_km2": CELL_AREA_KM2,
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
        return empty_cache_df()

    ee = initialize_ee(project_id=project_id)

    years = sorted(units_to_compute_df["year"].astype(int).unique().tolist())
    image_map = build_annual_image_map(ee=ee, dataset_id=dataset_id, years=years)
    extracted_at_utc = dt.datetime.now(dt.timezone.utc).isoformat()

    rows: list[dict[str, object]] = []
    total = len(units_to_compute_df)

    for idx, unit_row in units_to_compute_df.iterrows():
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
                "OS_2_FIG_10KM": unit_row["OS_2_FIG_10KM"],
                "E_2_FIG_10KM": unit_row["E_2_FIG_10KM"],
                "N_2_FIG_10KM": unit_row["N_2_FIG_10KM"],
                "sw_easting_m": int(float(unit_row["E_2_FIG_10KM"])),
                "sw_northing_m": int(float(unit_row["N_2_FIG_10KM"])),
                "cell_size_m": CELL_SIZE_M,
                "area_km2": CELL_AREA_KM2,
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
    for col in CACHE_COLUMNS:
        if col not in result.columns:
            result[col] = None
    return result[CACHE_COLUMNS].copy()


def merge_cache(existing_df: pd.DataFrame, newly_computed_df: pd.DataFrame) -> pd.DataFrame:
    if existing_df.empty and newly_computed_df.empty:
        return empty_cache_df()
    if existing_df.empty:
        merged = newly_computed_df.copy()
    elif newly_computed_df.empty:
        merged = existing_df.copy()
    else:
        recomputed_keys = set(newly_computed_df["embedding_key"].astype(str).tolist())
        keep_existing = existing_df[~existing_df["embedding_key"].astype(str).isin(recomputed_keys)].copy()
        merged = pd.concat([keep_existing, newly_computed_df], ignore_index=True)

    merged = merged[CACHE_COLUMNS].copy()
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


def main() -> None:
    args = parse_args()
    ensure_parquet_support()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    input_df = load_input_df(args.input_csv.resolve())
    resolved_df, unresolved_df = prepare_year_split(input_df)
    unresolved_report_df = build_unresolved_report(unresolved_df)

    resolved_df = resolved_df.copy()
    resolved_df["embedding_key"] = resolved_df["embedding_key"].astype(str)

    extraction_units_df = build_extraction_units(resolved_df)
    extraction_units_df["embedding_key"] = extraction_units_df["embedding_key"].astype(str)

    cache_parquet_path = output_dir / "embeddings_cache_year_grid_10km.parquet"
    cache_manifest_csv_path = output_dir / "embeddings_cache_year_grid_10km_manifest.csv"
    file_mapping_parquet_path = output_dir / "CS_Xplots_file_to_embedding_key.parquet"
    file_embeddings_parquet_path = output_dir / "CS_Xplots_embeddings_per_file.parquet"
    file_manifest_csv_path = output_dir / "CS_Xplots_embeddings_per_file_manifest.csv"
    unresolved_report_csv_path = output_dir / "CS_Xplots_unresolved_year_report.csv"

    existing_cache_df = load_existing_cache(cache_parquet_path)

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

    print(f"[input] rows total: {len(input_df)}")
    print(f"[input] rows resolved year: {len(resolved_df)}")
    print(f"[input] rows unresolved year: {len(unresolved_df)}")
    print(f"[keys] unique (year,grid) total: {len(extraction_units_df)}")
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
    cache_df.to_parquet(cache_parquet_path, index=False)

    cache_manifest_df = cache_df[
        ["embedding_key", "year", "OS_2_FIG_10KM", "status", "error_message"]
    ].copy()
    cache_manifest_df.to_csv(cache_manifest_csv_path, index=False)

    mapping_columns = [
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
    file_mapping_df = resolved_df[mapping_columns].copy()
    file_mapping_df.to_parquet(file_mapping_parquet_path, index=False)

    cache_join_cols = ["embedding_key", "status", *BAND_COLUMNS]
    merged_file_df = file_mapping_df.merge(cache_df[cache_join_cols], on="embedding_key", how="left")

    file_embeddings_df = merged_file_df[mapping_columns + BAND_COLUMNS].copy()
    file_embeddings_df.to_parquet(file_embeddings_parquet_path, index=False)

    file_manifest_df = merged_file_df[["file", "embedding_key", "year", "status"]].copy()
    file_manifest_df.to_csv(file_manifest_csv_path, index=False)

    unresolved_report_df.to_csv(unresolved_report_csv_path, index=False)

    validate_outputs(
        resolved_df=resolved_df,
        unresolved_report_df=unresolved_report_df,
        mapping_df=file_mapping_df,
        embeddings_per_file_df=file_embeddings_df,
    )

    ok_count = int((cache_df["status"].astype(str).str.lower() == "ok").sum())
    err_count = int((cache_df["status"].astype(str).str.lower() == "error").sum())

    print("[output] wrote:")
    print(f"  - {cache_parquet_path}")
    print(f"  - {cache_manifest_csv_path}")
    print(f"  - {file_mapping_parquet_path}")
    print(f"  - {file_embeddings_parquet_path}")
    print(f"  - {file_manifest_csv_path}")
    print(f"  - {unresolved_report_csv_path}")
    print("[summary]")
    print(f"  - cache rows: {len(cache_df)} (ok={ok_count}, error={err_count})")
    print(f"  - file->key rows: {len(file_mapping_df)}")
    print(f"  - file embeddings rows: {len(file_embeddings_df)}")
    print(f"  - unresolved-year rows: {len(unresolved_report_df)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
