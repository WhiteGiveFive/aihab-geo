#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

try:
    from extract_cs_embeddings import BAND_COLUMNS
    from export_public_file_embeddings import PUBLIC_COLUMNS, PUBLIC_MANIFEST_COLUMNS, SENSITIVE_COLUMNS
except ImportError:  # pragma: no cover - fallback for package-style imports
    from scripts.extract_cs_embeddings import BAND_COLUMNS
    from scripts.export_public_file_embeddings import PUBLIC_COLUMNS, PUBLIC_MANIFEST_COLUMNS, SENSITIVE_COLUMNS


EMBEDDING_KEY_PATTERN = re.compile(r"20\d{2}\|\d+\|\d+\|\d+")
SENSITIVE_NAME_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"(^|_)easting($|_)",
        r"(^|_)northing($|_)",
        r"coordinate",
        r"location",
        r"longitude",
        r"latitude",
        r"\blon\b",
        r"\blat\b",
        r"grid",
        r"cell",
        r"area",
        r"embedding_key",
    ]
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify public/desensitized file-level embedding outputs contain no pipeline location metadata."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Directory containing public/desensitized outputs.",
    )
    parser.add_argument(
        "--resolution-label",
        required=True,
        help="Resolution label used in public output filenames, such as 10m, 100m, or 1km.",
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
        "public_file_embeddings_parquet": input_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_public.parquet",
        "public_file_manifest_csv": input_dir / f"CS_Xplots_embeddings_per_file_{resolution_label}_public_manifest.csv",
    }


def ensure_input_files_exist(paths: dict[str, Path]) -> None:
    missing = [str(path) for path in paths.values() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Required public output files are missing: {missing}")


def find_sensitive_name_columns(columns: list[str]) -> list[str]:
    flagged: list[str] = []
    for column in columns:
        if column in SENSITIVE_COLUMNS:
            flagged.append(column)
            continue
        if any(pattern.search(column) for pattern in SENSITIVE_NAME_PATTERNS):
            flagged.append(column)
    return sorted(set(flagged))


def find_embedding_key_like_values(df: pd.DataFrame) -> list[str]:
    object_columns = list(df.select_dtypes(include=["object", "string"]).columns)
    found: list[str] = []
    for column in object_columns:
        values = df[column].dropna().astype(str)
        matches = values[values.map(lambda value: bool(EMBEDDING_KEY_PATTERN.fullmatch(value)))]
        for value in matches.head(5).tolist():
            found.append(f"{column}={value}")
    return found


def verify_public_outputs(public_df: pd.DataFrame, public_manifest_df: pd.DataFrame) -> list[str]:
    failures: list[str] = []

    if public_df.columns.tolist() != PUBLIC_COLUMNS:
        failures.append(
            "Public parquet columns do not exactly match the expected desensitized schema. "
            f"Expected {PUBLIC_COLUMNS}; found {public_df.columns.tolist()}"
        )

    if public_manifest_df.columns.tolist() != PUBLIC_MANIFEST_COLUMNS:
        failures.append(
            "Public manifest columns do not exactly match the expected desensitized schema. "
            f"Expected {PUBLIC_MANIFEST_COLUMNS}; found {public_manifest_df.columns.tolist()}"
        )

    sensitive_public_columns = find_sensitive_name_columns(public_df.columns.tolist())
    if sensitive_public_columns:
        failures.append(f"Public parquet contains sensitive-looking columns: {sensitive_public_columns}")

    sensitive_manifest_columns = find_sensitive_name_columns(public_manifest_df.columns.tolist())
    if sensitive_manifest_columns:
        failures.append(f"Public manifest contains sensitive-looking columns: {sensitive_manifest_columns}")

    missing_bands = [band for band in BAND_COLUMNS if band not in public_df.columns]
    if missing_bands:
        failures.append(f"Public parquet is missing embedding band columns: {missing_bands}")

    embedding_key_like_values = find_embedding_key_like_values(public_df)
    embedding_key_like_values.extend(find_embedding_key_like_values(public_manifest_df))
    if embedding_key_like_values:
        failures.append(f"Found embedding_key-like values in public outputs: {embedding_key_like_values[:10]}")

    return failures


def main() -> None:
    args = parse_args()
    ensure_parquet_support()

    input_paths = build_input_paths(input_dir=args.input_dir.resolve(), resolution_label=args.resolution_label)
    ensure_input_files_exist(input_paths)

    public_df = pd.read_parquet(input_paths["public_file_embeddings_parquet"])
    public_manifest_df = pd.read_csv(input_paths["public_file_manifest_csv"], dtype=str).fillna("")
    failures = verify_public_outputs(public_df=public_df, public_manifest_df=public_manifest_df)

    print("[verify]")
    print(f"  - public parquet: {input_paths['public_file_embeddings_parquet']}")
    print(f"  - public manifest: {input_paths['public_file_manifest_csv']}")
    print(f"  - public rows: {len(public_df)}")
    print(f"  - manifest rows: {len(public_manifest_df)}")
    print(f"  - public columns: {len(public_df.columns)}")
    print(f"  - manifest columns: {len(public_manifest_df.columns)}")

    if failures:
        print("[result] FAILED")
        for failure in failures:
            print(f"  - {failure}")
        sys.exit(1)

    print("[result] PASS: no pipeline location metadata, grid metadata, or embedding_key values detected.")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"[fatal] {err}", file=sys.stderr)
        sys.exit(1)
