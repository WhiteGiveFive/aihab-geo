#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

import pandas as pd

try:
    from grid_utils import format_resolution_label, normalize_photo_id
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.grid_utils import format_resolution_label, normalize_photo_id


CANONICAL_JOINED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "grid_sw_easting_m",
    "grid_sw_northing_m",
    "grid_cell_size_m",
    "grid_ref",
]
UNMATCHED_COLUMNS = ["file", "ID", "normalized_ID", "BH_PLOT_DESC", "reason"]
UNMATCHED_REASON = "No REP_ID match after normalization (strip+upper+XX->X)"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build a canonical joined photo-to-grid CSV from raw photo metadata and a lookup table "
            "that supplies British National Grid southwest-corner coordinates."
        )
    )
    parser.add_argument(
        "--photo-csv",
        type=Path,
        default=Path("cs_geo_reference/CS_Xplots_2019_23_NEW02OCT24.csv"),
        help="Input CSV containing photo metadata.",
    )
    parser.add_argument(
        "--lookup-csv",
        type=Path,
        default=Path("cs_geo_reference/CS_ALL_PLOT_WEB_CODES_WITH_10KM_AND_CS_CODE.csv"),
        help="Input CSV containing plot-to-grid mappings.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("cs_geo_reference"),
        help="Directory where the joined CSV and unmatched-ID report will be written.",
    )
    parser.add_argument(
        "--photo-file-column",
        default="file",
        help="Photo CSV column containing the file name.",
    )
    parser.add_argument(
        "--photo-id-column",
        default="ID",
        help="Photo CSV column containing the plot ID to match against the lookup.",
    )
    parser.add_argument(
        "--photo-label-column",
        default="BH_PLOT_DESC",
        help="Photo CSV column containing the habitat label.",
    )
    parser.add_argument(
        "--lookup-rep-id-column",
        default="REP_ID",
        help="Lookup CSV column containing the ID to match against normalized photo IDs.",
    )
    parser.add_argument(
        "--lookup-easting-column",
        default="E_2_FIG_10KM",
        help="Lookup CSV column containing the BNG southwest easting in meters.",
    )
    parser.add_argument(
        "--lookup-northing-column",
        default="N_2_FIG_10KM",
        help="Lookup CSV column containing the BNG southwest northing in meters.",
    )
    parser.add_argument(
        "--lookup-grid-ref-column",
        default=None,
        help="Optional lookup CSV column containing a human-readable grid reference label.",
    )
    parser.add_argument(
        "--grid-cell-size-m",
        required=True,
        type=int,
        help="Spatial resolution of the joined grid in meters.",
    )
    parser.add_argument(
        "--resolution-label",
        default=None,
        help="Optional label used in output filenames. Defaults to a value derived from --grid-cell-size-m, such as 1km or 100m.",
    )
    return parser.parse_args()


def ensure_required_columns(df: pd.DataFrame, required: list[str], name: str) -> None:
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"{name} is missing required columns: {missing}")


def load_csv(path: Path, required_columns: list[str], name: str) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"{name} not found: {path}")

    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [str(col).strip() for col in df.columns]
    ensure_required_columns(df, required_columns, name)
    for col in required_columns:
        df[col] = df[col].astype(str).str.strip()
    return df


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


def prepare_photo_df(
    photo_df: pd.DataFrame,
    file_column: str,
    id_column: str,
    label_column: str,
) -> pd.DataFrame:
    work = photo_df[[file_column, id_column, label_column]].copy()
    work = work.rename(
        columns={
            file_column: "file",
            id_column: "ID",
            label_column: "BH_PLOT_DESC",
        }
    )
    work["normalized_ID"] = work["ID"].map(normalize_photo_id)
    return work


def prepare_lookup_df(
    lookup_df: pd.DataFrame,
    rep_id_column: str,
    easting_column: str,
    northing_column: str,
    grid_ref_column: Optional[str],
) -> pd.DataFrame:
    source_columns = [rep_id_column, easting_column, northing_column]
    if grid_ref_column:
        source_columns.append(grid_ref_column)

    work = lookup_df[source_columns].copy()
    rename_map = {
        rep_id_column: "REP_ID",
        easting_column: "grid_sw_easting_m",
        northing_column: "grid_sw_northing_m",
    }
    if grid_ref_column:
        rename_map[grid_ref_column] = "grid_ref"

    work = work.rename(columns=rename_map)
    if "grid_ref" not in work.columns:
        work["grid_ref"] = ""

    work["REP_ID"] = work["REP_ID"].astype(str).str.strip()
    work["grid_ref"] = work["grid_ref"].astype(str).str.strip()
    work["grid_sw_easting_m"] = coerce_nonnegative_int_series(work["grid_sw_easting_m"], "grid_sw_easting_m")
    work["grid_sw_northing_m"] = coerce_nonnegative_int_series(work["grid_sw_northing_m"], "grid_sw_northing_m")
    work["REP_ID_norm"] = work["REP_ID"].astype(str).str.strip().str.upper()

    mapping_cols = ["grid_sw_easting_m", "grid_sw_northing_m", "grid_ref"]
    unique_counts = work.groupby("REP_ID_norm")[mapping_cols].nunique(dropna=False)
    conflicting = unique_counts[(unique_counts > 1).any(axis=1)]
    if not conflicting.empty:
        sample_rep_ids = conflicting.index.tolist()[:10]
        raise RuntimeError(
            "Lookup table contains REP_ID values that map to multiple grid cells. "
            f"Example REP_ID values: {sample_rep_ids}"
        )

    dedup = (
        work[["REP_ID", "REP_ID_norm", *mapping_cols]]
        .drop_duplicates()
        .sort_values(["REP_ID_norm", "REP_ID"])
        .drop_duplicates(subset=["REP_ID_norm"], keep="first")
        .reset_index(drop=True)
    )
    return dedup


def build_outputs(photo_df: pd.DataFrame, lookup_join_df: pd.DataFrame, grid_cell_size_m: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    merged = photo_df.merge(lookup_join_df, left_on="normalized_ID", right_on="REP_ID_norm", how="left")
    matched_mask = merged["REP_ID"].notna() & merged["REP_ID"].astype(str).ne("")

    joined_df = merged.loc[
        matched_mask,
        ["file", "ID", "BH_PLOT_DESC", "REP_ID", "grid_sw_easting_m", "grid_sw_northing_m", "grid_ref"],
    ].copy()
    joined_df["grid_sw_easting_m"] = joined_df["grid_sw_easting_m"].astype(int)
    joined_df["grid_sw_northing_m"] = joined_df["grid_sw_northing_m"].astype(int)
    joined_df["grid_cell_size_m"] = int(grid_cell_size_m)
    joined_df = joined_df[CANONICAL_JOINED_COLUMNS].copy()

    unmatched_df = merged.loc[~matched_mask, ["file", "ID", "normalized_ID", "BH_PLOT_DESC"]].copy()
    unmatched_df["reason"] = UNMATCHED_REASON
    unmatched_df = unmatched_df[UNMATCHED_COLUMNS].copy()
    return joined_df, unmatched_df


def build_output_paths(output_dir: Path, resolution_label: str) -> tuple[Path, Path]:
    joined_path = output_dir / f"CS_Xplots_joined_with_{resolution_label}_grid.csv"
    unmatched_path = output_dir / f"CS_Xplots_unmatched_ID_report_{resolution_label}.csv"
    return joined_path, unmatched_path


def main() -> None:
    args = parse_args()
    if args.grid_cell_size_m <= 0:
        raise ValueError("--grid-cell-size-m must be a positive integer.")

    photo_required = [args.photo_file_column, args.photo_id_column, args.photo_label_column]
    lookup_required = [args.lookup_rep_id_column, args.lookup_easting_column, args.lookup_northing_column]
    if args.lookup_grid_ref_column:
        lookup_required.append(args.lookup_grid_ref_column)

    photo_source_df = load_csv(args.photo_csv.resolve(), photo_required, "Photo CSV")
    lookup_source_df = load_csv(args.lookup_csv.resolve(), lookup_required, "Lookup CSV")

    photo_df = prepare_photo_df(
        photo_df=photo_source_df,
        file_column=args.photo_file_column,
        id_column=args.photo_id_column,
        label_column=args.photo_label_column,
    )
    lookup_df = prepare_lookup_df(
        lookup_df=lookup_source_df,
        rep_id_column=args.lookup_rep_id_column,
        easting_column=args.lookup_easting_column,
        northing_column=args.lookup_northing_column,
        grid_ref_column=args.lookup_grid_ref_column,
    )
    joined_df, unmatched_df = build_outputs(photo_df=photo_df, lookup_join_df=lookup_df, grid_cell_size_m=args.grid_cell_size_m)

    resolution_label = args.resolution_label or format_resolution_label(args.grid_cell_size_m)

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    joined_path, unmatched_path = build_output_paths(output_dir=output_dir, resolution_label=resolution_label)

    joined_df.to_csv(joined_path, index=False)
    unmatched_df.to_csv(unmatched_path, index=False)

    print("[output] wrote:")
    print(f"  - {joined_path}")
    print(f"  - {unmatched_path}")
    print("[summary]")
    print(f"  - photo rows: {len(photo_df)}")
    print(f"  - unique normalized lookup IDs: {len(lookup_df)}")
    print(f"  - matched rows: {len(joined_df)}")
    print(f"  - unmatched rows: {len(unmatched_df)}")
    print(f"  - grid cell size (m): {args.grid_cell_size_m}")
    print(f"  - resolution label: {resolution_label}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
