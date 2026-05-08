#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

try:
    from build_cs_joined_with_grid import ensure_required_columns
    from extract_cs_embeddings import BAND_COLUMNS
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.build_cs_joined_with_grid import ensure_required_columns
    from scripts.extract_cs_embeddings import BAND_COLUMNS


PUBLIC_METADATA_COLUMNS = ["file", "ID", "BH_PLOT_DESC", "REP_ID", "year", "year_source"]
PUBLIC_STATUS_COLUMNS = ["status", "error_message"]
PUBLIC_COLUMNS = [*PUBLIC_METADATA_COLUMNS, *BAND_COLUMNS, *PUBLIC_STATUS_COLUMNS]
PUBLIC_MANIFEST_COLUMNS = ["file", "year", "status"]
FILE_MANIFEST_REQUIRED_COLUMNS = ["file", "embedding_key", "year", "status"]
CACHE_MANIFEST_REQUIRED_COLUMNS = ["embedding_key", "error_message"]
SENSITIVE_COLUMNS = {
    "embedding_key",
    "grid_ref",
    "grid_sw_easting_m",
    "grid_sw_northing_m",
    "grid_cell_size_m",
    "cell_area_km2",
    "OS_2_FIG_10KM",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "sw_easting_m",
    "sw_northing_m",
    "cell_size_m",
    "area_km2",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export a public, file-level embedding table from canonical extraction outputs, removing "
            "coordinates, grid metadata, and embedding keys."
        )
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Directory containing canonical extraction outputs for one resolution.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory where public/desensitized outputs will be written.",
    )
    parser.add_argument(
        "--resolution-label",
        required=True,
        help="Resolution label used in canonical output filenames, such as 10m, 100m, or 1km.",
    )
    return parser.parse_args()


def ensure_parquet_support() -> None:
    try:
        import pyarrow  # noqa: F401
    except ImportError as err:
        raise RuntimeError(
            "Parquet support is required but pyarrow is not installed. "
            "Install with: pip install pyarrow"
        ) from err


def build_input_paths(input_dir: Path, resolution_label: str) -> dict[str, Path]:
    return {
        "file_embeddings_parquet": input_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}.parquet",
        "file_manifest_csv": input_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_manifest.csv",
        "cache_manifest_csv": input_dir / f"embeddings_cache_year_grid_{resolution_label}_manifest.csv",
    }


def build_output_paths(output_dir: Path, resolution_label: str) -> dict[str, Path]:
    return {
        "public_file_embeddings_parquet": output_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_public.parquet",
        "public_file_manifest_csv": output_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_public_manifest.csv",
    }


def ensure_input_files_exist(paths: dict[str, Path]) -> None:
    missing = [str(path) for path in paths.values() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Required input files are missing: {missing}")


def load_inputs(paths: dict[str, Path]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ensure_input_files_exist(paths)
    file_embeddings_df = pd.read_parquet(paths["file_embeddings_parquet"])
    file_manifest_df = pd.read_csv(paths["file_manifest_csv"], dtype=str).fillna("")
    cache_manifest_df = pd.read_csv(paths["cache_manifest_csv"], dtype=str).fillna("")
    return file_embeddings_df, file_manifest_df, cache_manifest_df


def add_join_key_columns(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    work = df.copy()
    for column in columns:
        work[f"__join_{column}"] = work[column].astype(str)
    return work


def build_public_tables(
    file_embeddings_df: pd.DataFrame,
    file_manifest_df: pd.DataFrame,
    cache_manifest_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    file_required = [*PUBLIC_METADATA_COLUMNS, "embedding_key", *BAND_COLUMNS]
    ensure_required_columns(file_embeddings_df, file_required, "File embeddings parquet")
    ensure_required_columns(file_manifest_df, FILE_MANIFEST_REQUIRED_COLUMNS, "File manifest CSV")
    ensure_required_columns(cache_manifest_df, CACHE_MANIFEST_REQUIRED_COLUMNS, "Cache manifest CSV")

    work = file_embeddings_df.copy()
    work["__row_order"] = range(len(work))

    file_manifest_work = file_manifest_df[FILE_MANIFEST_REQUIRED_COLUMNS].copy()
    cache_manifest_work = cache_manifest_df[CACHE_MANIFEST_REQUIRED_COLUMNS].copy()

    work = add_join_key_columns(work, ["file", "year", "embedding_key"])
    file_manifest_work = add_join_key_columns(file_manifest_work, ["file", "year", "embedding_key"])

    merged = work.merge(
        file_manifest_work[["__join_file", "__join_year", "__join_embedding_key", "status"]],
        on=["__join_file", "__join_year", "__join_embedding_key"],
        how="left",
        validate="many_to_one",
    )
    if len(merged) != len(work):
        raise RuntimeError(f"Public export row-count mismatch after status join: {len(merged)} != {len(work)}")
    if merged["status"].isna().any():
        missing_count = int(merged["status"].isna().sum())
        raise RuntimeError(f"Could not attach status for {missing_count} file embedding rows.")

    merged = add_join_key_columns(merged, ["embedding_key"])
    cache_manifest_work = add_join_key_columns(cache_manifest_work, ["embedding_key"])
    merged = merged.merge(
        cache_manifest_work[["__join_embedding_key", "error_message"]],
        on="__join_embedding_key",
        how="left",
        validate="many_to_one",
    )
    if len(merged) != len(work):
        raise RuntimeError(f"Public export row-count mismatch after error-message join: {len(merged)} != {len(work)}")
    if merged["error_message"].isna().any():
        missing_count = int(merged["error_message"].isna().sum())
        raise RuntimeError(f"Could not attach error_message for {missing_count} file embedding rows.")

    merged = merged.sort_values("__row_order").reset_index(drop=True)
    merged["status"] = merged["status"].fillna("")
    merged["error_message"] = merged["error_message"].fillna("")

    ensure_required_columns(merged, PUBLIC_COLUMNS, "Public output table")
    public_df = merged[PUBLIC_COLUMNS].copy()
    leaked_columns = sorted(SENSITIVE_COLUMNS.intersection(public_df.columns))
    if leaked_columns:
        raise RuntimeError(f"Public output contains sensitive/internal columns: {leaked_columns}")

    public_manifest_df = public_df[PUBLIC_MANIFEST_COLUMNS].copy()
    return public_df, public_manifest_df


def main() -> None:
    args = parse_args()
    ensure_parquet_support()

    input_paths = build_input_paths(input_dir=args.input_dir.resolve(), resolution_label=args.resolution_label)
    output_paths = build_output_paths(output_dir=args.output_dir.resolve(), resolution_label=args.resolution_label)

    file_embeddings_df, file_manifest_df, cache_manifest_df = load_inputs(input_paths)
    public_df, public_manifest_df = build_public_tables(
        file_embeddings_df=file_embeddings_df,
        file_manifest_df=file_manifest_df,
        cache_manifest_df=cache_manifest_df,
    )

    output_paths["public_file_embeddings_parquet"].parent.mkdir(parents=True, exist_ok=True)
    public_df.to_parquet(output_paths["public_file_embeddings_parquet"], index=False)
    public_manifest_df.to_csv(output_paths["public_file_manifest_csv"], index=False)

    missing_band_values = int(public_df[BAND_COLUMNS].isna().sum().sum())
    status_counts = public_df["status"].fillna("").astype(str).value_counts(dropna=False).to_dict()

    print("[output] wrote:")
    print(f"  - {output_paths['public_file_embeddings_parquet']}")
    print(f"  - {output_paths['public_file_manifest_csv']}")
    print("[summary]")
    print(f"  - input rows: {len(file_embeddings_df)}")
    print(f"  - public output rows: {len(public_df)}")
    print(f"  - status counts: {status_counts}")
    print(f"  - missing embedding band values: {missing_band_values}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
