# AIHab Geo

This repository maps Countryside Survey photo records to British National Grid cells and extracts Google Earth Engine annual satellite embeddings for those locations.

The current workflow has four parts:

1. Build a joined photo-to-grid input in either:
   - generic canonical form with [scripts/build_cs_joined_with_grid.py](scripts/build_cs_joined_with_grid.py)
   - legacy 10 km compatibility form with [scripts/build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py)
2. Exploratory notebook work in [output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb](output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb)
3. Batch extraction and caching in [scripts/extract_cs_embeddings.py](scripts/extract_cs_embeddings.py)
4. Similarity analysis in [output/jupyter-notebook/cs-embedding-similarity-analysis.ipynb](output/jupyter-notebook/cs-embedding-similarity-analysis.ipynb)

## Repository Layout

- `cs_geo_reference/`
  - Source CSVs for Countryside Survey plots and an example 10 km lookup table
  - Joined and derived CSV/parquet outputs from the extraction pipeline
- `scripts/`
  - Reproducible preprocessing, extraction, and shared grid-utility scripts
- `tests/`
  - Regression and synthetic tests for legacy 10 km and generic resolution-aware workflows
- `output/jupyter-notebook/`
  - Experimental notebooks used to validate extraction logic and analyze extracted embeddings
- `notebooks/`
  - Markdown guides for notebook outputs

## Project Goal

The goal is to attach one reusable Google satellite embedding vector to each photo record.

The important design choice is that embeddings are not sampled at a point. Instead, they are aggregated over the full British National Grid cell associated with the photo record.

That gives:

- one 64-dimensional embedding per unique `(year, grid_cell_size_m, grid square)`
- a cache that avoids recomputing repeated file locations
- a file-level dataset where multiple photos can share the same cached embedding

## Input Data

### 1. Photo metadata

[CS_Xplots_2019_23_NEW02OCT24.csv](cs_geo_reference/CS_Xplots_2019_23_NEW02OCT24.csv)

Important columns:

- `file`
- `ID`
- `BH_PLOT_DESC`

### 2. Plot-to-grid lookup

[CS_ALL_PLOT_WEB_CODES_WITH_10KM_AND_CS_CODE.csv](cs_geo_reference/CS_ALL_PLOT_WEB_CODES_WITH_10KM_AND_CS_CODE.csv)

Important columns:

- `REP_ID`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `OS_2_FIG_10KM`

This file is an example 10 km lookup table. The generic join-builder can also work with third-party lookup files that use different column names, as long as those columns are supplied via CLI flags.

### 3. Joined photo-to-grid table

[CS_Xplots_joined_with_10km_grid.csv](cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv)

This is the batch-extraction input used by the script.

It is rebuilt from the two source CSVs by:

[build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py)

Important columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `OS_2_FIG_10KM`

Related output:

- [CS_Xplots_unmatched_ID_report.csv](cs_geo_reference/CS_Xplots_unmatched_ID_report.csv)
  - photo rows that could not be matched to any `REP_ID` after normalization

### 4. Canonical joined input schema for generic runs

For non-legacy runs, the extractor also accepts a canonical joined CSV with these required columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`

Optional column:

- `grid_ref`

This is the schema written by:

[build_cs_joined_with_grid.py](scripts/build_cs_joined_with_grid.py)

## Preprocessing Join Script

The generic reproducible photo-to-grid join is implemented in:

[build_cs_joined_with_grid.py](scripts/build_cs_joined_with_grid.py)

### What it does

1. Loads the raw photo metadata CSV
2. Loads a lookup CSV that provides British National Grid southwest-corner coordinates
3. Normalizes photo `ID` values
4. Validates that each normalized `REP_ID` maps to a single grid cell
5. Joins matched photo rows to `REP_ID` grid metadata
6. Writes a canonical joined CSV used by the extraction pipeline
7. Writes an unmatched-ID report for rows that could not be joined

### CLI

Example generic run:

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

Important flags:

- `--photo-csv`
  - raw photo metadata input
- `--lookup-csv`
  - `REP_ID` to grid lookup input
- `--output-dir`
  - directory where the joined CSV and unmatched-ID report are written
- `--photo-file-column`
  - photo CSV column containing the file name
- `--photo-id-column`
  - photo CSV column matched to the lookup `REP_ID`
- `--photo-label-column`
  - photo CSV column containing the habitat label
- `--lookup-rep-id-column`
  - lookup CSV column containing the ID to match against normalized photo IDs
- `--lookup-easting-column`
  - lookup CSV column containing the BNG southwest easting in meters
- `--lookup-northing-column`
  - lookup CSV column containing the BNG southwest northing in meters
- `--lookup-grid-ref-column`
  - optional human-readable grid label column
- `--grid-cell-size-m`
  - required spatial resolution in meters for the joined grid
- `--resolution-label`
  - optional filename label; defaults to a derived label such as `1km` or `100m`

### Output artifacts

The generic preprocessing script writes two files under the chosen output directory.

#### 1. `CS_Xplots_joined_with_{resolution}_grid.csv`

Matched photo rows with the canonical columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`
- `grid_ref`

#### 2. `CS_Xplots_unmatched_ID_report_{resolution}.csv`

Photo rows that could not be matched after normalization.

Columns:

- `file`
- `ID`
- `normalized_ID`
- `BH_PLOT_DESC`
- `reason`

### Legacy 10 km compatibility wrapper

[build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py) remains available as a thin wrapper over the generic join-builder.

It preserves:

- the current 10 km command
- the current 10 km filenames
- the current 10 km joined CSV column layout

## Key Decisions and Clarifications

These are the main assumptions established during development.

### ID mapping rule

Photo `ID` values are matched to `REP_ID` values using a normalization rule:

- trim whitespace
- uppercase
- collapse repeated `XX` to `X`

Example:

- `405XX1` maps to `405X1`

This mapping is applied by [build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py) when it rebuilds [CS_Xplots_joined_with_10km_grid.csv](cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv) and [CS_Xplots_unmatched_ID_report.csv](cs_geo_reference/CS_Xplots_unmatched_ID_report.csv).

### One joined file = one resolution

The generic extractor assumes one joined CSV corresponds to one spatial resolution.

That means:

- all rows in a canonical input file must share the same `grid_cell_size_m`
- if you want `100m` and `1km` embeddings, run the workflow separately for each file

### Meaning of the OS grid reference

An OS reference such as `NO 8000 8000` is treated as a British National Grid cell in `EPSG:27700`.

For this project, the operational assumption is:

- legacy `E_2_FIG_10KM` / `N_2_FIG_10KM` and canonical `grid_sw_easting_m` / `grid_sw_northing_m` are the southwest corner of the grid cell
- the extraction AOI is the full rectangle:
  - `[E, N, E + grid_cell_size_m, N + grid_cell_size_m]`

So if the southwest corner is `(380000, 780000)` and `grid_cell_size_m = 10000`, the AOI is the full 10 km by 10 km square:

- xmin = `380000`
- ymin = `780000`
- xmax = `390000`
- ymax = `790000`

### Google embedding dataset

The Earth Engine dataset used here is:

- `GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL`

Important implication:

- it is an annual product
- embeddings are not available at monthly or daily resolution from this dataset

### What `mosaic()` means here

The code uses:

```python
emb_img = emb_ic.filterDate(start, end).mosaic()
```

In this dataset, `mosaic()` is used for spatial stitching of yearly image tiles, not for temporal averaging within a year.

Key point:

- the year is fixed first using `filterDate`
- multiple spatial tiles for that same annual layer are stitched into one image

### Aggregation rule

Embeddings are aggregated using:

- `ee.Image.reduceRegion`
- `ee.Reducer.mean()`
- full grid-cell geometry

This produces one mean 64D embedding vector `A00` to `A63` for each unique `(year, grid_cell_size_m, grid square)`.

### `maxPixels` default

The notebook used `maxPixels=1e13` successfully for 10 km square aggregation.

The batch script originally used a much smaller default and hit errors such as:

```text
Image.reduceRegion: Too many pixels in the region
```

The script now defaults to:

- `--max-pixels 10000000000000`

to match the notebook behavior.

## Notebooks

### Loading and extraction notebook

[google-earth-embeddings-loading-experiment.ipynb](output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb)

It documents and tests:

- Earth Engine authentication and initialization
- loading annual satellite embeddings
- understanding yearly tiling and `mosaic()`
- point extraction with `sampleRegions`
- small raster downloads as NPY
- 10 km grid aggregation with `reduceRegions`
- mean embedding extraction for a known OS square
- map-based visual checks with `geemap`

Use this notebook when you need to inspect geometry assumptions, troubleshoot Earth Engine behavior, or test a small number of locations interactively.

### Similarity analysis notebook

[cs-embedding-similarity-analysis.ipynb](output/jupyter-notebook/cs-embedding-similarity-analysis.ipynb)

This notebook starts from the extracted cache and analyzes relationships between:

- embedding similarity
- habitat-label mixtures from `BH_PLOT_DESC`
- geographic separation between 10 km squares

It exports reusable tables and figures under `output/analysis/embedding-similarity/`, including:

- pairwise embedding comparisons
- top-5 nearest-neighbor tables
- label-overlap versus embedding-similarity summaries
- audience-facing figures for PCA, geography, nearest-neighbor structure, and overlap trends

For a detailed walkthrough of the notebook and every output artifact, see:

[cs-embedding-similarity-analysis-guide.md](notebooks/cs-embedding-similarity-analysis-guide.md)

## Batch Extraction Script

The batch pipeline is implemented in:

[extract_cs_embeddings.py](scripts/extract_cs_embeddings.py)

### What it does

1. Loads the joined CSV
2. Detects or validates the input schema
3. Parses a year from the `file` name
4. Drops rows whose year cannot be determined
5. Builds a unique cache key:
   - `embedding_key = "{year}|{grid_cell_size_m}|{grid_sw_easting_m}|{grid_sw_northing_m}"`
6. Deduplicates to one extraction unit per unique `(year, resolution, grid)`
7. Loads annual embeddings from Earth Engine
8. Builds the AOI from the southwest corner and `grid_cell_size_m`
9. Computes mean `A00` to `A63`
10. Writes cache and file-level artifacts

### Year parsing policy

The script extracts years from `file` using two rules:

1. Prefer a date token like `-YYYYMMDD-`
2. Otherwise use the last standalone `20xx` token in the filename

If neither works, the row is written to an unresolved-year report and excluded from embedding extraction.

This rule avoids mistakes like interpreting `IMG_2057_2019.jpg` as year `2057`; the script correctly falls back to `2019`.

### CLI

Example smoke test:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv \
  --input-schema legacy10km \
  --project-id avid-ace-488612-i1 \
  --output-dir cs_geo_reference \
  --limit 5
```

Example generic canonical run at `1km`:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output_dir/CS_Xplots_joined_with_1km_grid.csv \
  --input-schema canonical \
  --project-id avid-ace-488612-i1 \
  --output-dir output_dir \
  --limit 5
```

Example full legacy 10 km run:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv \
  --input-schema legacy10km \
  --project-id avid-ace-488612-i1 \
  --output-dir cs_geo_reference
```

Important flags:

- `--project-id`
  - Google Cloud project used for Earth Engine
- `--input-csv`
  - joined input table
- `--input-schema`
  - one of `auto`, `legacy10km`, or `canonical`
- `--output-dir`
  - where outputs are written
- `--limit`
  - useful for smoke tests
- `--force-refresh`
  - recompute all cache keys instead of reusing existing successful rows
- `--max-pixels`
  - defaults to `10000000000000`

## Authentication Notes

The script and the notebook both depend on Earth Engine credentials.

If the notebook works but the script does not, the common causes are:

- different Python environments
- missing stored Earth Engine credentials
- `ee.Initialize(project=...)` failing and falling back to `ee.Authenticate()`

In practice, once you authenticate successfully in the notebook, the batch script can usually reuse the same stored credentials.

## Batch Output Artifacts

The batch script writes six files per run.

Behavior differs by mode:

- legacy `10km` mode preserves the current unsuffixed filenames
- canonical runs write the same artifact types with a resolution suffix such as `1km` or `100m`

### 1. `embeddings_cache_year_grid_10km.parquet`

One row per unique `(year, 10 km grid square)`.

This is the main reusable cache.

Important columns:

- `embedding_key`
- `year`
- `year_source`
- `OS_2_FIG_10KM`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `sw_easting_m`
- `sw_northing_m`
- `cell_size_m`
- `area_km2`
- `A00` to `A63`
- `status`
- `error_message`
- `extracted_at_utc`

For canonical runs, the cache filename becomes:

- `embeddings_cache_year_grid_{resolution}.parquet`

and the metadata columns are:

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

### 2. `embeddings_cache_year_grid_10km_manifest.csv`

Lightweight summary of the cache.

Columns:

- `embedding_key`
- `year`
- `OS_2_FIG_10KM`
- `status`
- `error_message`

Useful for quick inspection of which cache keys succeeded or failed.

### 3. `CS_Xplots_file_to_embedding_key.parquet`

One row per input file with the cache key assigned.

Columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `OS_2_FIG_10KM`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `year`
- `year_source`
- `embedding_key`

Use this when you want normalized storage without repeating the actual embedding vectors.

### 4. `CS_Xplots_embeddings_per_file.parquet`

One row per input file with embedding values attached.

Columns:

- everything from `CS_Xplots_file_to_embedding_key.parquet`
- `A00` to `A63`

Use this when you want a directly analysis-ready table.

### 5. `CS_Xplots_embeddings_per_file_manifest.csv`

Lightweight file-level summary.

Columns:

- `file`
- `embedding_key`
- `year`
- `status`

If you run a smoke test with `--limit`, some rows may have blank status because their cache key was not computed yet.

### 6. `CS_Xplots_unresolved_year_report.csv`

Rows dropped because no valid year could be parsed from `file`.

Columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `OS_2_FIG_10KM`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `reason`

## Why Parquet Is Used

The main outputs are written as `.parquet` because Parquet is:

- smaller than CSV for wide numeric tables
- faster to load in pandas
- better at preserving numeric types

CSV is still used for manifests and reports because it is easy to inspect manually.

## How to Load the Outputs

Example:

```python
import pandas as pd

cache_df = pd.read_parquet("cs_geo_reference/embeddings_cache_year_grid_10km.parquet")
file_df = pd.read_parquet("cs_geo_reference/CS_Xplots_embeddings_per_file.parquet")

print(cache_df.head())
print(file_df.head())
```

## Current Known Behavior

- A smoke test with `--limit 5` computes only five cache keys
- those cache keys can map to many files
- file-level rows whose keys were not computed yet will have no attached embeddings
- rerunning the script without `--limit` will continue from the cache and fill in the remaining keys

## Third-Party Extraction Guide

For a shareable step-by-step guide covering:

- the canonical joined CSV schema
- the generic join-builder
- smoke-test and full-run extraction commands
- resolution-aware output names
- common failure modes and troubleshooting

see:

[THIRD_PARTY_EMBEDDING_EXTRACTION.md](THIRD_PARTY_EMBEDDING_EXTRACTION.md)

## Practical Workflow

### Legacy 10 km workflow

1. Validate Earth Engine access in the notebook.
2. Rebuild the joined input table and unmatched-ID report with:

```bash
python3 scripts/build_cs_joined_with_10km_grid.py \
  --photo-csv cs_geo_reference/CS_Xplots_2019_23_NEW02OCT24.csv \
  --lookup-csv cs_geo_reference/CS_ALL_PLOT_WEB_CODES_WITH_10KM_AND_CS_CODE.csv \
  --output-dir cs_geo_reference
```

3. Run a small extraction smoke test with `--limit`.
4. Inspect:
   - `embeddings_cache_year_grid_10km_manifest.csv`
   - `CS_Xplots_embeddings_per_file_manifest.csv`
5. If statuses are good, run the full script without `--limit`.
6. Use:
   - `embeddings_cache_year_grid_10km.parquet` for deduplicated storage
   - `CS_Xplots_embeddings_per_file.parquet` for downstream modeling

### Generic third-party workflow

1. Build or prepare a canonical joined CSV with:
   - `file`, `ID`, `BH_PLOT_DESC`, `REP_ID`
   - `grid_sw_easting_m`, `grid_sw_northing_m`, `grid_cell_size_m`
   - optional `grid_ref`
2. If needed, build that file with:

```bash
python3 scripts/build_cs_joined_with_grid.py \
  --photo-csv path/to/photos.csv \
  --lookup-csv path/to/lookup.csv \
  --output-dir output_dir \
  --grid-cell-size-m 1000
```

3. Run a smoke test with:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output_dir/CS_Xplots_joined_with_1km_grid.csv \
  --input-schema canonical \
  --output-dir output_dir \
  --project-id YOUR_GCP_PROJECT_ID \
  --limit 5
```

4. Inspect the suffixed manifests.
5. Run the full extraction without `--limit`.
6. Share [THIRD_PARTY_EMBEDDING_EXTRACTION.md](THIRD_PARTY_EMBEDDING_EXTRACTION.md) with external users who need the detailed workflow.

### Collaborator BNG location-table workflow

If a collaborator provides a CS table that already contains British National Grid point coordinates in columns such as `Easting_M` and `Northing_M`, convert it directly to the canonical extractor schema with:

```bash
python3 scripts/build_cs_joined_from_bng_locations.py \
  --input-csv path/to/collaborator_cs_locations.csv \
  --output-dir output_dir \
  --grid-cell-size-m 10000 \
  --coordinate-role point
```

Coordinate roles:

- `point`
  - default; treats `Easting_M` / `Northing_M` as plot or photo point locations and snaps each row to the containing grid cell
- `center`
  - treats coordinates as the center of the requested extraction cell
- `southwest`
  - treats coordinates as the already-computed southwest corner of the extraction cell

The script writes:

- `CS_Xplots_joined_with_{resolution}_grid.csv`

Then run the normal canonical extractor using the csv output from the previous step, for example:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output_dir/CS_Xplots_joined_with_100m_grid.csv \
  --input-schema canonical \
  --output-dir output_dir \
  --project-id YOUR_GCP_PROJECT_ID
```

Canonical extractor outputs remain resolution-suffixed, for example:

- `CS_Xplots_embeddings_per_file_100m.parquet`
- `CS_Xplots_file_to_embedding_key_100m.parquet`
- `embeddings_cache_year_grid_100m.parquet`

### Public/desensitized export workflow

The extraction outputs contain grid coordinates and internal `embedding_key` values. If outputs need to be shared without location information, keep the full extraction outputs internally and create a public file-level export with:

```bash
python3 scripts/export_public_file_embeddings.py \
  --input-dir output_dir \
  --output-dir output_dir_public \
  --resolution-label 100m
```

The public parquet output is:

- `CS_Xplots_embeddings_per_file_{resolution}_public.parquet`

It keeps:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `year`
- `year_source`
- `A00` to `A63`
- `status`
- `error_message`

It removes:

- coordinates and grid metadata
- `embedding_key`
- cache-level outputs

## Earth Engine Authentication

### Use browser auth without gcloud
```
earthengine authenticate --auth_mode=localhost
```
Then test with: 
```
python3 -c "import ee; ee.Initialize(project=Your-Project-ID); print('Earth Engine initialized')"
```

## Version Control Guidance

The script and notebook are source artifacts and are usually worth tracking:

- [scripts/extract_cs_embeddings.py](scripts/extract_cs_embeddings.py)
- [output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb](output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb)

The generated CSV/parquet outputs may or may not belong in version control, depending on whether you want to store derived data in Git.
