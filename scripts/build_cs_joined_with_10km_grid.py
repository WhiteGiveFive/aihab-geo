#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from build_cs_joined_with_grid import build_outputs, load_csv, prepare_lookup_df, prepare_photo_df
    from grid_utils import LEGACY_CELL_SIZE_M
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.build_cs_joined_with_grid import build_outputs, load_csv, prepare_lookup_df, prepare_photo_df
    from scripts.grid_utils import LEGACY_CELL_SIZE_M


LEGACY_JOINED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "OS_2_FIG_10KM",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Rebuild the joined Countryside Survey photo-to-10km-grid CSV and the unmatched-ID report "
            "from the raw photo metadata and plot lookup tables."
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
        help="Input CSV containing REP_ID to 10km grid mappings.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("cs_geo_reference"),
        help="Directory where the joined CSV and unmatched-ID report will be written.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    photo_df = load_csv(args.photo_csv.resolve(), ["file", "ID", "BH_PLOT_DESC"], "Photo CSV")
    lookup_df = load_csv(
        args.lookup_csv.resolve(),
        ["REP_ID", "E_2_FIG_10KM", "N_2_FIG_10KM", "OS_2_FIG_10KM"],
        "Lookup CSV",
    )

    prepared_photo_df = prepare_photo_df(photo_df=photo_df, file_column="file", id_column="ID", label_column="BH_PLOT_DESC")
    prepared_lookup_df = prepare_lookup_df(
        lookup_df=lookup_df,
        rep_id_column="REP_ID",
        easting_column="E_2_FIG_10KM",
        northing_column="N_2_FIG_10KM",
        grid_ref_column="OS_2_FIG_10KM",
    )
    joined_df, unmatched_df = build_outputs(
        photo_df=prepared_photo_df,
        lookup_join_df=prepared_lookup_df,
        grid_cell_size_m=LEGACY_CELL_SIZE_M,
    )

    legacy_joined_df = joined_df.rename(
        columns={
            "grid_sw_easting_m": "E_2_FIG_10KM",
            "grid_sw_northing_m": "N_2_FIG_10KM",
            "grid_ref": "OS_2_FIG_10KM",
        }
    )
    legacy_joined_df = legacy_joined_df[LEGACY_JOINED_COLUMNS].copy()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    joined_path = output_dir / "CS_Xplots_joined_with_10km_grid.csv"
    unmatched_path = output_dir / "CS_Xplots_unmatched_ID_report.csv"

    legacy_joined_df.to_csv(joined_path, index=False)
    unmatched_df.to_csv(unmatched_path, index=False)

    print("[output] wrote:")
    print(f"  - {joined_path}")
    print(f"  - {unmatched_path}")
    print("[summary]")
    print(f"  - photo rows: {len(prepared_photo_df)}")
    print(f"  - unique normalized lookup IDs: {len(prepared_lookup_df)}")
    print(f"  - matched rows: {len(legacy_joined_df)}")
    print(f"  - unmatched rows: {len(unmatched_df)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
