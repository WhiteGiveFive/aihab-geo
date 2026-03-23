from __future__ import annotations

import re


LEGACY_CELL_SIZE_M = 10_000
LEGACY_RESOLUTION_LABEL = "10km"
REPEATED_X_PATTERN = re.compile(r"X{2,}")


def normalize_photo_id(value: str) -> str:
    normalized = value.strip().upper()
    return REPEATED_X_PATTERN.sub("X", normalized)


def format_resolution_label(cell_size_m: int) -> str:
    if cell_size_m <= 0:
        raise ValueError(f"cell_size_m must be positive, got {cell_size_m}")
    if cell_size_m % 1000 == 0:
        return f"{cell_size_m // 1000}km"
    return f"{cell_size_m}m"


def build_embedding_key(year: int, cell_size_m: int, easting_m: int, northing_m: int) -> str:
    return f"{year}|{cell_size_m}|{easting_m}|{northing_m}"

