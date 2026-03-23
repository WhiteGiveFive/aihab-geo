# AIHab Geo

This repository maps Countryside Survey photo records to 10 km Ordnance Survey grid squares and extracts Google Earth Engine annual satellite embeddings for those locations.

The current workflow has four parts:

1. Rebuild the joined photo-to-grid input in [scripts/build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py)
2. Exploratory notebook work in [output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb](output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb)
3. Batch extraction and caching in [scripts/extract_cs_embeddings.py](scripts/extract_cs_embeddings.py)
4. Similarity analysis in [output/jupyter-notebook/cs-embedding-similarity-analysis.ipynb](output/jupyter-notebook/cs-embedding-similarity-analysis.ipynb)

## Repository Layout

- `cs_geo_reference/`
  - Source CSVs for Countryside Survey plots and OS grid references
  - Joined and derived CSV/parquet outputs from the extraction pipeline
- `scripts/`
  - Reproducible preprocessing and extraction scripts
- `output/jupyter-notebook/`
  - Experimental notebooks used to validate extraction logic and analyze extracted embeddings
- `notebooks/`
  - Markdown guides for notebook outputs

## Project Goal

The goal is to attach one reusable Google satellite embedding vector to each photo record.

The important design choice is that embeddings are not sampled at a point. Instead, they are aggregated over the entire 10 km by 10 km OS grid square associated with the photo record.

That gives:

- one 64-dimensional embedding per unique `(year, 10 km grid square)`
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

## Preprocessing Join Script

The reproducible photo-to-grid join is implemented in:

[build_cs_joined_with_10km_grid.py](scripts/build_cs_joined_with_10km_grid.py)

### What it does

1. Loads the raw photo metadata CSV
2. Loads the plot-to-grid lookup CSV
3. Normalizes photo `ID` values
4. Validates that each normalized `REP_ID` maps to a single 10 km grid square
5. Joins matched photo rows to `REP_ID` grid metadata
6. Writes the joined CSV used by the extraction pipeline
7. Writes an unmatched-ID report for rows that could not be joined

### CLI

Example run:

```bash
python3 scripts/build_cs_joined_with_10km_grid.py \
  --photo-csv cs_geo_reference/CS_Xplots_2019_23_NEW02OCT24.csv \
  --lookup-csv cs_geo_reference/CS_ALL_PLOT_WEB_CODES_WITH_10KM_AND_CS_CODE.csv \
  --output-dir cs_geo_reference
```

Important flags:

- `--photo-csv`
  - raw photo metadata input
- `--lookup-csv`
  - `REP_ID` to 10 km grid lookup input
- `--output-dir`
  - directory where the joined CSV and unmatched-ID report are written

### Output artifacts

The preprocessing script writes two files under `cs_geo_reference/` by default.

#### 1. `CS_Xplots_joined_with_10km_grid.csv`

Matched photo rows with the columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `REP_ID`
- `E_2_FIG_10KM`
- `N_2_FIG_10KM`
- `OS_2_FIG_10KM`

#### 2. `CS_Xplots_unmatched_ID_report.csv`

Photo rows that could not be matched after normalization.

Columns:

- `file`
- `ID`
- `normalized_ID`
- `BH_PLOT_DESC`
- `reason`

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

### Meaning of the OS grid reference

An OS reference such as `NO 8000 8000` is treated as a 10 km grid square in British National Grid (`EPSG:27700`).

For this project, the operational assumption is:

- `E_2_FIG_10KM` and `N_2_FIG_10KM` are the southwest corner of the 10 km square
- the extraction AOI is the full rectangle:
  - `[E, N, E + 10000, N + 10000]`

So if the southwest corner is `(380000, 780000)`, the AOI is the full 10 km by 10 km square:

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
- full 10 km square geometry

This produces one mean 64D embedding vector `A00` to `A63` for each unique `(year, grid square)`.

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
2. Validates the required columns
3. Parses a year from the `file` name
4. Drops rows whose year cannot be determined
5. Builds a unique cache key:
   - `embedding_key = "{year}|{E_2_FIG_10KM}|{N_2_FIG_10KM}"`
6. Deduplicates to one extraction unit per unique `(year, grid)`
7. Loads annual embeddings from Earth Engine
8. Builds the 10 km AOI from the southwest corner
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
  --project-id avid-ace-488612-i1 \
  --input-csv cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv \
  --output-dir cs_geo_reference \
  --limit 5
```

Example full run:

```bash
python3 scripts/extract_cs_embeddings.py \
  --project-id avid-ace-488612-i1 \
  --input-csv cs_geo_reference/CS_Xplots_joined_with_10km_grid.csv \
  --output-dir cs_geo_reference
```

Important flags:

- `--project-id`
  - Google Cloud project used for Earth Engine
- `--input-csv`
  - joined input table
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

The batch script writes six files under `cs_geo_reference/` by default.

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

## Practical Workflow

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

## Version Control Guidance

The script and notebook are source artifacts and are usually worth tracking:

- [scripts/extract_cs_embeddings.py](scripts/extract_cs_embeddings.py)
- [output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb](output/jupyter-notebook/google-earth-embeddings-loading-experiment.ipynb)

The generated CSV/parquet outputs may or may not belong in version control, depending on whether you want to store derived data in Git.
