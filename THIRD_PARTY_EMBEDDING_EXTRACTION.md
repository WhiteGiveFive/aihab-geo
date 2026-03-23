# Third-Party BNG Embedding Extraction Guide

This guide explains how a third party can use this repository to extract annual Google satellite embeddings for British National Grid cells at user-defined spatial resolutions.

It covers the generic resolution-aware workflow. The existing 10 km commands remain available as a compatibility path and are documented in [README.md](README.md).

## 1. What You Need

- A Python environment with:
  - `pandas`
  - `pyarrow`
  - `earthengine-api`
- Access to the Earth Engine dataset:
  - `GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL`
- A Google Cloud project ID that can initialize Earth Engine

Example installation:

```bash
pip install pandas pyarrow earthengine-api
```

## 2. Core Assumptions

- All coordinates are British National Grid southwest-corner coordinates in meters.
- One joined CSV corresponds to one spatial resolution.
- Embeddings are extracted over the full grid cell and averaged with `reduceRegion(..., reducer=mean)`.
- The extractor infers year from the `file` name using the existing `-YYYYMMDD-` / last-`20xx` rules.

## 3. Canonical Joined CSV Schema

For generic runs, the extractor accepts a canonical joined CSV with these required columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`

Optional column:

- `grid_ref`

Minimal example:

```csv
file,ID,BH_PLOT_DESC,REP_ID,grid_sw_easting_m,grid_sw_northing_m,grid_cell_size_m,grid_ref
img-20230101-a.jpg,P1,Bog,P1,320000,510000,1000,NY custom
img-20230101-b.jpg,P2,Fen,P2,321000,511000,1000,
```

Important:

- `grid_cell_size_m` must be the same for every row in one file.
- `grid_ref` is optional metadata only.
- The source of truth is the numeric southwest corner plus `grid_cell_size_m`.

## 4. Building the Joined CSV

### Option A: You already have the canonical joined CSV

If you can prepare the canonical joined CSV yourself, you can skip directly to extraction.

### Option B: Use the generic join-builder in this repo

Use [scripts/build_cs_joined_with_grid.py](scripts/build_cs_joined_with_grid.py) when your lookup file uses different column names.

Example:

```bash
python3 scripts/build_cs_joined_with_grid.py \
  --photo-csv path/to/photos.csv \
  --lookup-csv path/to/lookup.csv \
  --output-dir output_dir \
  --photo-file-column file \
  --photo-id-column ID \
  --photo-label-column BH_PLOT_DESC \
  --lookup-rep-id-column REP_ID \
  --lookup-easting-column easting_m \
  --lookup-northing-column northing_m \
  --lookup-grid-ref-column grid_ref \
  --grid-cell-size-m 1000
```

This writes:

- `CS_Xplots_joined_with_1km_grid.csv`
- `CS_Xplots_unmatched_ID_report_1km.csv`

If your lookup file does not contain a human-readable grid label, omit `--lookup-grid-ref-column`.

## 5. Smoke Test Extraction

Run a small smoke test first:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output_dir/CS_Xplots_joined_with_1km_grid.csv \
  --input-schema canonical \
  --output-dir output_dir \
  --project-id YOUR_GCP_PROJECT_ID \
  --limit 5
```

What this does:

- validates the canonical schema
- validates that `grid_cell_size_m` is constant within the file
- builds one cache key per `(year, cell_size_m, southwest_corner)`
- skips any keys already present in the matching cache parquet with `status=ok`

## 6. Full Extraction

After the smoke test succeeds, rerun without `--limit`:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output_dir/CS_Xplots_joined_with_1km_grid.csv \
  --input-schema canonical \
  --output-dir output_dir \
  --project-id YOUR_GCP_PROJECT_ID
```

## 7. Output Files

For a `1km` run, the extractor writes:

- `embeddings_cache_year_grid_1km.parquet`
- `embeddings_cache_year_grid_1km_manifest.csv`
- `CS_Xplots_file_to_embedding_key_1km.parquet`
- `CS_Xplots_embeddings_per_file_1km.parquet`
- `CS_Xplots_embeddings_per_file_1km_manifest.csv`
- `CS_Xplots_unresolved_year_report_1km.csv`

For `100m`, the same pattern becomes `..._100m...`.

Key output columns for generic runs:

- `embedding_key`
- `year`
- `year_source`
- `grid_ref`
- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`
- `cell_area_km2`
- `A00` to `A63`
- `status`
- `error_message`
- `extracted_at_utc`

## 8. Troubleshooting

### Mixed resolutions in one file

If the extractor reports multiple `grid_cell_size_m` values, split your data into one file per resolution and rerun separately.

### Non-numeric coordinates

The extractor requires numeric `grid_sw_easting_m`, `grid_sw_northing_m`, and `grid_cell_size_m`. Fix the input CSV and rerun.

### Unmatched IDs during join-building

Inspect the generated `CS_Xplots_unmatched_ID_report_{resolution}.csv`. The join-builder normalizes photo IDs by:

- trimming whitespace
- uppercasing
- collapsing repeated `XX` to `X`

### Earth Engine authentication failures

If initialization fails, the script falls back to `ee.Authenticate()` automatically. Make sure the same Python environment has valid Earth Engine credentials.

## 9. Legacy 10 km Compatibility

The repository still supports the existing 10 km path:

- [scripts/build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py)
- [scripts/extract_cs_embeddings.py](scripts/extract_cs_embeddings.py) with the default `CS_Xplots_joined_with_10km_grid.csv`

That path preserves the current 10 km filenames and 10 km-specific output columns for backward compatibility.
