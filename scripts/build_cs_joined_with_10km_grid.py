#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd


PHOTO_REQUIRED_COLUMNS = ["file", "ID", "BH_PLOT_DESC"]
LOOKUP_REQUIRED_COLUMNS = ["REP_ID", "E_2_FIG_10KM", "N_2_FIG_10KM", "OS_2_FIG_10KM"]
JOINED_COLUMNS = [
    "file",
    "ID",
    "BH_PLOT_DESC",
    "REP_ID",
    "E_2_FIG_10KM",
    "N_2_FIG_10KM",
    "OS_2_FIG_10KM",
]
UNMATCHED_COLUMNS = ["file", "ID", "normalized_ID", "BH_PLOT_DESC", "reason"]
UNMATCHED_REASON = "No REP_ID match after normalization (strip+upper+XX->X)"
REPEATED_X_PATTERN = re.compile(r"X{2,}")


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


def ensure_required_columns(df: pd.DataFrame, required: list[str], name: str) -> None:
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"{name} is missing required columns: {missing}")


def load_csv(path: Path, required_columns: list[str], name: str) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"{name} not found: {path}")

    df = pd.read_csv(path, dtype=str).fillna("")
    ensure_required_columns(df, required_columns, name)
    for col in required_columns:
        df[col] = df[col].astype(str).str.strip()
    return df


def normalize_photo_id(value: str) -> str:
    normalized = value.strip().upper()
    return REPEATED_X_PATTERN.sub("X", normalized)


def prepare_lookup_df(lookup_df: pd.DataFrame) -> pd.DataFrame:
    work = lookup_df.copy()
    work["REP_ID_norm"] = work["REP_ID"].astype(str).str.strip().str.upper()

    mapping_cols = ["E_2_FIG_10KM", "N_2_FIG_10KM", "OS_2_FIG_10KM"]
    unique_counts = work.groupby("REP_ID_norm")[mapping_cols].nunique(dropna=False)
    conflicting = unique_counts[(unique_counts > 1).any(axis=1)]
    if not conflicting.empty:
        sample_rep_ids = conflicting.index.tolist()[:10]
        raise RuntimeError(
            "Lookup table contains REP_ID values that map to multiple 10km grid cells. "
            f"Example REP_ID values: {sample_rep_ids}"
        )

    # The lookup contains repeated survey-year rows; keep one stable grid mapping per normalized REP_ID.
    dedup = (
        work[["REP_ID", "REP_ID_norm", *mapping_cols]]
        .drop_duplicates()
        .sort_values(["REP_ID_norm", "REP_ID"])
        .drop_duplicates(subset=["REP_ID_norm"], keep="first")
        .reset_index(drop=True)
    )
    return dedup


def build_outputs(photo_df: pd.DataFrame, lookup_join_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    work = photo_df.copy()
    work["normalized_ID"] = work["ID"].map(normalize_photo_id)

    merged = work.merge(lookup_join_df, left_on="normalized_ID", right_on="REP_ID_norm", how="left")

    matched_mask = merged["REP_ID"].notna() & merged["REP_ID"].astype(str).ne("")

    joined_df = merged.loc[matched_mask, JOINED_COLUMNS].copy()
    unmatched_df = merged.loc[~matched_mask, ["file", "ID", "normalized_ID", "BH_PLOT_DESC"]].copy()
    unmatched_df["reason"] = UNMATCHED_REASON
    unmatched_df = unmatched_df[UNMATCHED_COLUMNS].copy()

    return joined_df, unmatched_df


def main() -> None:
    args = parse_args()

    photo_df = load_csv(args.photo_csv.resolve(), PHOTO_REQUIRED_COLUMNS, "Photo CSV")
    lookup_df = load_csv(args.lookup_csv.resolve(), LOOKUP_REQUIRED_COLUMNS, "Lookup CSV")
    lookup_join_df = prepare_lookup_df(lookup_df)
    joined_df, unmatched_df = build_outputs(photo_df, lookup_join_df)

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    joined_path = output_dir / "CS_Xplots_joined_with_10km_grid.csv"
    unmatched_path = output_dir / "CS_Xplots_unmatched_ID_report.csv"

    joined_df.to_csv(joined_path, index=False)
    unmatched_df.to_csv(unmatched_path, index=False)

    print("[output] wrote:")
    print(f"  - {joined_path}")
    print(f"  - {unmatched_path}")
    print("[summary]")
    print(f"  - photo rows: {len(photo_df)}")
    print(f"  - unique normalized lookup IDs: {len(lookup_join_df)}")
    print(f"  - matched rows: {len(joined_df)}")
    print(f"  - unmatched rows: {len(unmatched_df)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
