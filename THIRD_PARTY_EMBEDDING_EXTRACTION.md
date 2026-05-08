# Collaborator Workflow: Extract And Share Google Satellite Embeddings

This guide explains the collaborator workflow for extracting annual Google satellite embeddings from a Countryside Survey table that already contains British National Grid coordinates.

The workflow has four stages:

1. Preprocess the collaborator table into the canonical grid-cell input.
2. Extract embeddings and keep the full outputs internally.
3. Export desensitized public outputs without location fields.
4. Verify the public outputs before sharing.

The examples below use `100m` resolution.

## 1. Required Input Data

The collaborator input table must be a CSV with one row per file/photo record.

Required columns:

- `file`
- `ID`
- `BH_PLOT_DESC`
- `Easting_M`
- `Northing_M`

The table may also contain the other CS metadata columns, such as:

- `BH_PLOT`
- `PH_PLOT`
- `PH_PLOT_DESC`
- `BH_POLY`
- `BH_POLYDESC`
- `PH_POLY`
- `PH_POLY_DESC`

Only the required columns are used by the preprocessing script.

Minimal example:

```csv
file,ID,BH_PLOT,BH_PLOT_DESC,PH_PLOT,PH_PLOT_DESC,BH_POLY,BH_POLYDESC,PH_POLY,PH_POLY_DESC,Easting_M,Northing_M
ATT1139_405XX1_2021_photo2-20210923-102312.jpg,405XX1,10,Dwarf Shrub Heath,,,10,Dwarf Shrub Heath,,,405318.3,565486.8
ATT522_705XX4_2020_photo3-20200917-141332.jpg,705XX4,11,"Fen, Marsh, Swamp",,,11,"Fen, Marsh, Swamp",,,251082.7,657934.2
```

Coordinate requirements:

- `Easting_M` and `Northing_M` must be British National Grid coordinates in meters (`EPSG:27700`).
- Plausible coordinate bounds are checked:
  - `0 <= Easting_M <= 700000`
  - `0 <= Northing_M <= 1300000`
- Invalid BNG coordinates and will be rejected.

## 2. Environment And Authentication

Install dependencies:

```bash
python3 -m pip install pandas pyarrow earthengine-api
```

Authenticate Earth Engine:

```bash
earthengine authenticate --auth_mode=localhost
```

Check that your project can initialize Earth Engine:

```bash
python3 -c "import ee; ee.Initialize(project='YOUR_GCP_PROJECT_ID'); print('Earth Engine initialized')"
```

If your environment uses a different authentication flow, follow the prompt from `earthengine authenticate` and then rerun the initialization check.

## 3. Stage 1: Preprocess The Collaborator Table

The extractor does not consume raw `Easting_M` and `Northing_M` directly. First convert them to a canonical joined CSV with:

- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`

For a `100m` run:

```bash
python3 scripts/build_cs_joined_from_bng_locations.py \
  --input-csv path/to/collaborator_cs_locations.csv \
  --output-dir output/collaborator_100m/full \
  --grid-cell-size-m 100 \
  --coordinate-role point
```

This writes:

```text
output/collaborator_100m/full/CS_Xplots_joined_with_100m_grid.csv
```

### Important preprocessing options

`--grid-cell-size-m`

- Spatial resolution in meters.
- Valid range: `10` to `10000`.
- Must be a multiple of `10`.
- For this guide, use `100`.

`--coordinate-role`

- `point`
  - Default and recommended for plot/photo coordinates.
  - Treats `Easting_M` and `Northing_M` as a point inside a grid cell.
  - Snaps each point down to the southwest corner of the containing grid cell.
- `center`
  - Treats input coordinates as grid-cell centers.
  - Subtracts half the cell size to derive the southwest corner.
- `southwest`
  - Treats input coordinates as already being the grid-cell southwest corner.

For example, with `--grid-cell-size-m 100` and `--coordinate-role point`:

```text
Easting_M=405318.3, Northing_M=565486.8
-> grid_sw_easting_m=405300, grid_sw_northing_m=565400
```

## 4. Stage 2: Extract Full Embeddings

Run a small smoke test first:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output/collaborator_100m/full/CS_Xplots_joined_with_100m_grid.csv \
  --input-schema canonical \
  --output-dir output/collaborator_100m/full \
  --project-id YOUR_GCP_PROJECT_ID \
  --limit 5
```

If the smoke test succeeds, run the full extraction:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output/collaborator_100m/full/CS_Xplots_joined_with_100m_grid.csv \
  --input-schema canonical \
  --output-dir output/collaborator_100m/full \
  --project-id YOUR_GCP_PROJECT_ID
```

The extractor uses:

- Earth Engine dataset: `GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL`
- reduction geometry: full BNG grid-cell rectangle
- reduction scale: `10m`
- reduction CRS: `EPSG:27700`
- output bands: `A00` to `A63`

Do not set `--scale 100` for a `100m` run. Keep the default `--scale 10` so each `100m` cell is represented by the mean of the underlying 10 m embedding pixels.

### Full extraction outputs

For `100m`, full outputs are written under `output/collaborator_100m/full/`:

- `embeddings_cache_year_grid_100m.parquet`
- `embeddings_cache_year_grid_100m_manifest.csv`
- `CS_Xplots_file_to_embedding_key_100m.parquet`
- `CS_Xplots_embeddings_per_file_100m.parquet`
- `CS_Xplots_embeddings_per_file_100m_manifest.csv`
- `CS_Xplots_unresolved_year_report_100m.csv`

These full outputs are for internal checking and reproducibility. Do not share them if location information must remain private.

The full outputs contain location-related fields such as:

- `embedding_key`
- `grid_ref`
- `grid_sw_easting_m`
- `grid_sw_northing_m`
- `grid_cell_size_m`
- `cell_area_km2`

`embedding_key` is also sensitive because it encodes:

```text
year|grid_cell_size_m|grid_sw_easting_m|grid_sw_northing_m
```

## 5. Stage 3: Export Desensitized Public Outputs

Create the public/shareable file-level output:

```bash
python3 scripts/export_public_file_embeddings.py \
  --input-dir output/collaborator_100m/full \
  --output-dir output/collaborator_100m/public \
  --resolution-label 100m
```

This writes:

- `output/collaborator_100m/public/CS_Xplots_embeddings_per_file_100m_public.parquet`
- `output/collaborator_100m/public/CS_Xplots_embeddings_per_file_100m_public_manifest.csv`

### Public parquet columns

The public parquet contains exactly:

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

- coordinates
- grid metadata
- `embedding_key`
- cache-level outputs

`year_source` records how `year` was inferred from the filename:

- `date8`: from a filename date token such as `-20210923-`
- `token_last`: from the last standalone `20xx` token in the filename

## 6. Stage 4: Verify Public Outputs

Before sharing, run:

```bash
python3 scripts/verify_public_file_embeddings.py \
  --input-dir output/collaborator_100m/public \
  --resolution-label 100m
```

A successful run prints:

```text
[result] PASS: no pipeline location metadata, grid metadata, or embedding_key values detected.
```

The verifier checks that:

- the public parquet has the expected public schema
- the public manifest has only `file`, `year`, and `status`
- no coordinate or grid metadata columns are present
- no `embedding_key` column is present
- no value looks like an internal `embedding_key`
- all `A00` to `A63` columns are present

This verifies that pipeline-generated location fields have been removed. It does not prove that `file`, `ID`, or `REP_ID` cannot be linked to locations using external private knowledge.

## 7. Fully Worked 100m Command Set

Replace `path/to/collaborator_cs_locations.csv` and `YOUR_GCP_PROJECT_ID` before running.

```bash
mkdir -p output/collaborator_100m/full output/collaborator_100m/public
```

```bash
python3 scripts/build_cs_joined_from_bng_locations.py \
  --input-csv path/to/collaborator_cs_locations.csv \
  --output-dir output/collaborator_100m/full \
  --grid-cell-size-m 100 \
  --coordinate-role point
```

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output/collaborator_100m/full/CS_Xplots_joined_with_100m_grid.csv \
  --input-schema canonical \
  --output-dir output/collaborator_100m/full \
  --project-id YOUR_GCP_PROJECT_ID \
  --limit 5
```

If the smoke test succeeds:

```bash
python3 scripts/extract_cs_embeddings.py \
  --input-csv output/collaborator_100m/full/CS_Xplots_joined_with_100m_grid.csv \
  --input-schema canonical \
  --output-dir output/collaborator_100m/full \
  --project-id YOUR_GCP_PROJECT_ID
```

```bash
python3 scripts/export_public_file_embeddings.py \
  --input-dir output/collaborator_100m/full \
  --output-dir output/collaborator_100m/public \
  --resolution-label 100m
```

```bash
python3 scripts/verify_public_file_embeddings.py \
  --input-dir output/collaborator_100m/public \
  --resolution-label 100m
```

Share only files from:

```text
output/collaborator_100m/public/
```

Keep files under:

```text
output/collaborator_100m/full/
```

as internal/private extraction records.

## 8. Troubleshooting

### Authentication fails because `gcloud` is missing

Use browser auth:

```bash
earthengine authenticate --auth_mode=localhost
```

Then rerun:

```bash
python3 -c "import ee; ee.Initialize(project='YOUR_GCP_PROJECT_ID'); print('Earth Engine initialized')"
```

### Coordinate values are rejected

Check that `Easting_M` and `Northing_M` are BNG meters, not another CRS or a shifted/scaled export.

Valid-looking BNG examples:

```text
405318.3, 565486.8
251082.7, 657934.2
```

### Public verification fails

Do not edit public outputs manually. Regenerate them from the full extraction outputs:

```bash
python3 scripts/export_public_file_embeddings.py \
  --input-dir output/collaborator_100m/full \
  --output-dir output/collaborator_100m/public \
  --resolution-label 100m
```

Then rerun the verifier.

### Some rows have no year

Rows without a parseable year are written to:

```text
CS_Xplots_unresolved_year_report_100m.csv
```

The extractor expects either:

- a filename date token like `-20210923-`
- or a standalone `20xx` token
