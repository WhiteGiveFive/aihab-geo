#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import pandas as pd

try:
    from build_cs_joined_with_grid import CANONICAL_JOINED_COLUMNS, ensure_required_columns
    from grid_utils import format_resolution_label, normalize_photo_id
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.build_cs_joined_with_grid import CANONICAL_JOINED_COLUMNS, ensure_required_columns
    from scripts.grid_utils import format_resolution_label, normalize_photo_id


COORDINATE_ROLES = ["point", "southwest", "center"]
MIN_GRID_CELL_SIZE_M = 10
MAX_GRID_CELL_SIZE_M = 10_000
GRID_CELL_SIZE_MULTIPLE_M = 10
BNG_EASTING_MIN_M = 0
BNG_EASTING_MAX_M = 700_000
BNG_NORTHING_MIN_M = 0
BNG_NORTHING_MAX_M = 1_300_000
INTEGER_TOLERANCE = 1e-9


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build a canonical joined photo-to-grid CSV from a Countryside Survey table that already "
            "contains British National Grid coordinate columns."
        )
    )
    parser.add_argument(
        "--input-csv",
        type=Path,
        required=True,
        help="Input CSV containing photo metadata plus BNG coordinate columns.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("cs_geo_reference"),
        help="Directory where the canonical joined CSV will be written.",
    )
    parser.add_argument(
        "--grid-cell-size-m",
        required=True,
        type=int,
        help="Grid cell size in meters. Must be between 10 and 10000, inclusive, and a multiple of 10.",
    )
    parser.add_argument(
        "--coordinate-role",
        choices=COORDINATE_ROLES,
        default="point",
        help=(
            "How to interpret the input coordinates: point snaps to the containing grid cell, "
            "southwest treats coordinates as the grid southwest corner, and center subtracts half the cell size."
        ),
    )
    parser.add_argument("--file-column", default="file", help="Input column containing the file name.")
    parser.add_argument("--id-column", default="ID", help="Input column containing the plot/photo ID.")
    parser.add_argument("--label-column", default="BH_PLOT_DESC", help="Input column containing the habitat label.")
    parser.add_argument("--easting-column", default="Easting_M", help="Input column containing BNG easting in meters.")
    parser.add_argument("--northing-column", default="Northing_M", help="Input column containing BNG northing in meters.")
    parser.add_argument(
        "--resolution-label",
        default=None,
        help="Optional label used in output filenames. Defaults to a value derived from --grid-cell-size-m, such as 10m or 10km.",
    )
    return parser.parse_args()


def validate_grid_cell_size(cell_size_m: int) -> None:
    if cell_size_m < MIN_GRID_CELL_SIZE_M or cell_size_m > MAX_GRID_CELL_SIZE_M:
        raise ValueError(
            f"--grid-cell-size-m must be between {MIN_GRID_CELL_SIZE_M} and {MAX_GRID_CELL_SIZE_M}, got {cell_size_m}"
        )
    if cell_size_m % GRID_CELL_SIZE_MULTIPLE_M != 0:
        raise ValueError(f"--grid-cell-size-m must be a multiple of {GRID_CELL_SIZE_MULTIPLE_M}, got {cell_size_m}")


def load_location_csv(path: Path, required_columns: list[str]) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")

    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [str(col).strip() for col in df.columns]
    ensure_required_columns(df, required_columns, "Input CSV")
    for col in required_columns:
        df[col] = df[col].astype(str).str.strip()
    return df


def parse_coordinate(raw_value: str, column_name: str, row_number: int) -> float:
    try:
        value = float(str(raw_value).strip())
    except ValueError as err:
        raise ValueError(f"Column {column_name} contains a non-numeric value at row {row_number}: {raw_value!r}") from err
    if not math.isfinite(value):
        raise ValueError(f"Column {column_name} contains a non-finite value at row {row_number}: {raw_value!r}")
    return value


def validate_bng_coordinate(easting_m: float, northing_m: float, row_number: int) -> None:
    if not (BNG_EASTING_MIN_M <= easting_m <= BNG_EASTING_MAX_M):
        raise ValueError(
            f"Input easting is outside plausible BNG bounds at row {row_number}: "
            f"{easting_m!r} not in [{BNG_EASTING_MIN_M}, {BNG_EASTING_MAX_M}]"
        )
    if not (BNG_NORTHING_MIN_M <= northing_m <= BNG_NORTHING_MAX_M):
        raise ValueError(
            f"Input northing is outside plausible BNG bounds at row {row_number}: "
            f"{northing_m!r} not in [{BNG_NORTHING_MIN_M}, {BNG_NORTHING_MAX_M}]"
        )


def require_integer_meter(value: float, label: str, row_number: int) -> int:
    nearest = round(value)
    if not math.isclose(value, nearest, rel_tol=0.0, abs_tol=INTEGER_TOLERANCE):
        raise ValueError(f"{label} must resolve to an integer meter coordinate at row {row_number}: {value!r}")
    return int(nearest)


def derive_grid_southwest(
    easting_m: float,
    northing_m: float,
    cell_size_m: int,
    coordinate_role: str,
    row_number: int,
) -> tuple[int, int]:
    validate_bng_coordinate(easting_m=easting_m, northing_m=northing_m, row_number=row_number)

    if coordinate_role == "point":
        sw_easting = int(math.floor(easting_m / cell_size_m) * cell_size_m)
        sw_northing = int(math.floor(northing_m / cell_size_m) * cell_size_m)
    elif coordinate_role == "southwest":
        sw_easting = require_integer_meter(easting_m, "Southwest easting", row_number)
        sw_northing = require_integer_meter(northing_m, "Southwest northing", row_number)
    elif coordinate_role == "center":
        half_cell = cell_size_m / 2.0
        sw_easting = require_integer_meter(easting_m - half_cell, "Center-derived southwest easting", row_number)
        sw_northing = require_integer_meter(northing_m - half_cell, "Center-derived southwest northing", row_number)
    else:  # pragma: no cover - argparse prevents this path
        raise ValueError(f"Unsupported coordinate role: {coordinate_role}")

    if sw_easting < BNG_EASTING_MIN_M or sw_northing < BNG_NORTHING_MIN_M:
        raise ValueError(
            f"Derived southwest coordinate is outside plausible BNG bounds at row {row_number}: "
            f"({sw_easting}, {sw_northing})"
        )
    if sw_easting > BNG_EASTING_MAX_M or sw_northing > BNG_NORTHING_MAX_M:
        raise ValueError(
            f"Derived southwest coordinate is outside plausible BNG bounds at row {row_number}: "
            f"({sw_easting}, {sw_northing})"
        )

    return sw_easting, sw_northing


def build_joined_df(
    source_df: pd.DataFrame,
    file_column: str,
    id_column: str,
    label_column: str,
    easting_column: str,
    northing_column: str,
    grid_cell_size_m: int,
    coordinate_role: str,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for idx, row in source_df.iterrows():
        row_number = int(idx) + 2
        easting_m = parse_coordinate(row[easting_column], easting_column, row_number)
        northing_m = parse_coordinate(row[northing_column], northing_column, row_number)
        sw_easting, sw_northing = derive_grid_southwest(
            easting_m=easting_m,
            northing_m=northing_m,
            cell_size_m=grid_cell_size_m,
            coordinate_role=coordinate_role,
            row_number=row_number,
        )
        original_id = str(row[id_column]).strip()
        rows.append(
            {
                "file": str(row[file_column]).strip(),
                "ID": original_id,
                "BH_PLOT_DESC": str(row[label_column]).strip(),
                "REP_ID": normalize_photo_id(original_id),
                "grid_sw_easting_m": sw_easting,
                "grid_sw_northing_m": sw_northing,
                "grid_cell_size_m": int(grid_cell_size_m),
                "grid_ref": "",
            }
        )

    return pd.DataFrame(rows, columns=CANONICAL_JOINED_COLUMNS)


def build_output_path(output_dir: Path, resolution_label: str) -> Path:
    return output_dir / f"CS_Xplots_joined_with_{resolution_label}_grid.csv"


def main() -> None:
    args = parse_args()
    validate_grid_cell_size(args.grid_cell_size_m)

    required_columns = [
        args.file_column,
        args.id_column,
        args.label_column,
        args.easting_column,
        args.northing_column,
    ]
    source_df = load_location_csv(args.input_csv.resolve(), required_columns=required_columns)
    joined_df = build_joined_df(
        source_df=source_df,
        file_column=args.file_column,
        id_column=args.id_column,
        label_column=args.label_column,
        easting_column=args.easting_column,
        northing_column=args.northing_column,
        grid_cell_size_m=args.grid_cell_size_m,
        coordinate_role=args.coordinate_role,
    )

    resolution_label = args.resolution_label or format_resolution_label(args.grid_cell_size_m)
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    joined_path = build_output_path(output_dir=output_dir, resolution_label=resolution_label)
    joined_df.to_csv(joined_path, index=False)

    unique_cells = joined_df[["grid_sw_easting_m", "grid_sw_northing_m"]].drop_duplicates()
    print("[output] wrote:")
    print(f"  - {joined_path}")
    print("[summary]")
    print(f"  - input rows: {len(source_df)}")
    print(f"  - output rows: {len(joined_df)}")
    print(f"  - unique grid cells: {len(unique_cells)}")
    print(f"  - grid cell size (m): {args.grid_cell_size_m}")
    print(f"  - coordinate role: {args.coordinate_role}")
    print(f"  - resolution label: {resolution_label}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
