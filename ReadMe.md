# gen2phen-resolv — Ontology Resolver

Resolves phenotype, ethnicity and drug terms to ontology IDs using the EBI OLS4 API and the GWAS Catalog.

Your source columns (`Phenotype`, `Ethnicity`, `Drug_Name` …) are **never changed**. Results go only into the `_onto_code` / `_onto_term` columns.

## How it works

Each term is matched in this order, stopping at the first hit:

| Step | Source | Status |
|---|---|---|
| 1 | Your mappings file (`--mappings`) | `mapped` |
| 2 | GWAS Catalog trait mappings (`--gwas auto`) | `gwas` or `gwas_multi` |
| 3 | OLS4 exact label match | `exact` |
| 4 | OLS4 normalised match | `normalized` |
| 5 | OLS4 synonym match | `synonym` |
| 6 | MeSH-style rewrite → GWAS/OLS strict | `rescued` |
| 7 | OLS4 fuzzy match | `fuzzy` |
| — | Nothing found | `unmatched` or `error` |

Steps 2 and 6 (GWAS and MeSH rewrites) apply to phenotype columns only. Drug columns go straight to OLS (steps 3–7). Pharmacogenomic sentences (e.g. "is associated with decreased dose of warfarin") are tagged `pgx_statement` and skipped.

## Requirements

```bash
pip install pandas requests openpyxl
```

Old `.xls` files also need `pip install xlrd`.

## Layout

```text
gen2phen-resolv/
├── resolve_csv.py
├── README.md
├── mappings.csv                        # manual overrides (optional)
├── .ols_cache_v3.json                  # OLS cache (auto-created)
├── gwas-catalog-trait-mappings.tsv     # auto-downloaded with --gwas auto
├── samples/                            # input files go here
└── output/                             # results written here
```

## Quick start

### 1. Place your files in `samples/`

```text
samples/
├── clinphen_cancer_oct_2026.xlsx
└── clinphen_cvd_oct_2026.xlsx
```

### 2. Run the resolver

Always use `--pheno-cols` and `--eth-cols` to specify which columns to resolve. Auto-detection picks up columns like `Age_at_diagnosis` because they contain "diagnos", which produces wrong results.

**Cancer file:**

```bash
python3 resolve_csv.py samples/clinphen_cancer_oct_2026.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"
```

**CVD file:**

```bash
python3 resolve_csv.py samples/clinphen_cvd_oct_2026.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"
```

**File with a drug column:**

```bash
python3 resolve_csv.py samples/pharmacogene_data.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --ontology drug=chebi \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --drug-cols "Drug_Name"
```

You should see output like:

```
  Columns (source -> results):
    [phenotype] Phenotype -> Phenotype_onto_code / Phenotype_onto_term
    [ethnicity] Ethnicity -> Ethnicity_onto_code / Ethnicity_onto_term
    [drug] Drug_Name -> Drug_Name_onto_code / Drug_Name_onto_term
```

If it lists extra source columns (e.g. `Mean_Age_at_Diagnosis`), the wrong columns were detected. Add `--pheno-cols`, `--eth-cols` and `--drug-cols` to restrict.

At the end of the run it confirms:

```
  Source columns unchanged: Phenotype, Ethnicity
```

### 3. Check the output

```bash
ls output/
```

Three files per run:

| File | What it is |
|---|---|
| `*_resolved.xlsx` | Your file with the ontology columns filled (same extension as the input) |
| `*_terms.csv` | Every unique term looked up and its match result |
| `*_review.csv` | Only terms needing review |

### 4. Review terms that need attention

```bash
cat output/clinphen_cancer_oct_2026_review.csv
cat output/clinphen_cvd_oct_2026_review.csv
```

Check each row:

| Status | What to do |
|---|---|
| `gwas_multi` | Multiple IDs returned — pick the right one and add to `mappings.csv` |
| `unmatched` | No match — fix spelling or add to `mappings.csv` |
| `rescued` | MeSH rewrite found a match — verify it is correct |
| `fuzzy` | Best guess — verify every one |

### 5. Create mappings for unresolved terms

Create or update `mappings.csv` in the script directory:

```csv
type,input_term,id,label
phenotype,Breast Cancer,MONDO:0007254,breast cancer
phenotype,Breast & Ovarian Cancer,MONDO:0007254; MONDO:0005140,breast cancer; ovarian cancer
drug,Warfarin,CHEBI:10033,warfarin
```

Then re-run with `--mappings`. Rows that already have a code and term are kept, so to apply new mappings to rows filled in an earlier run, run on the original file again or add `--overwrite`:

```bash
python3 resolve_csv.py samples/clinphen_cancer_oct_2026.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --mappings mappings.csv
```

### 6. Import into Gen2Phen

```bash
# Copy resolved files
cp output/clinphen_cancer_*_resolved*.xlsx ../Gen2Phen/import_csv/
cp output/clinphen_cvd_*_resolved*.xlsx ../Gen2Phen/import_csv/

# Import
cd ../Gen2Phen
docker compose exec djangoapp python manage.py load_data --dry-run   # check first
docker compose exec djangoapp python manage.py load_data             # import
```

## Column types and ontologies

The script supports three column types, each with its own default ontology and resolution behaviour:

| Type | Default ontology | GWAS lookup | MeSH rescue | Use for |
|---|---|---|---|---|
| **phenotype** | `efo, mondo, hp, doid` | Yes | Yes | Disease names, phenotype terms, traits |
| **ethnicity** | `hancestro, afpo` | No | No | Ancestry, ethnicity, race |
| **drug** | `chebi` | No | No | Drug names, medications, chemical compounds |

## How columns are detected

The script reads header names and matches by keyword:

| Header contains | Treated as | Default ontologies |
|---|---|---|
| `phenotype`, `trait`, `disease`, `condition`, `outcome`, `diagnos` | phenotype | `efo, mondo, hp, doid` |
| `ethnic`, `ancestr`, `race` | ethnicity | `hancestro, afpo` |
| `drug`, `medication`, `medicine` | drug | `chebi` |

Headers ending in `_onto_code`, `_onto_term` or `_match_status` are output columns and are never treated as source columns.

Drug column auto-detection skips headers containing `dose`, `dosage`, `date`, `start`, `onset`, `route`, `frequency`, `unit`, or `status` (e.g. `Drug_dose` or `drug_start_date` are not looked up).

Override detection with `--pheno-cols`, `--eth-cols` and `--drug-cols` (names are matched case-insensitively):

```bash
python3 resolve_csv.py file.xlsx \
  --pheno-cols "Phenotype,Trait" \
  --eth-cols "Ethnicity,Ancestry" \
  --drug-cols "Drug_Name,Medication"
```

## Output columns

Each source column gets two result columns:

```
Phenotype   ->  Phenotype_onto_code, Phenotype_onto_term
Ethnicity   -> Ethnicity_onto_code, Ethnicity_onto_term
Drug_Name   -> Drug_Name_onto_code, Drug_Name_onto_term
```

- **Columns already in your file are filled in place**, wherever they sit. They are matched case-insensitively and are never duplicated.
- **Missing columns are created.** In Excel files they are added at the end of the sheet, so no existing cell moves. In CSV/TSV files they are inserted next to their source column.
- **Existing results are kept.** A row whose `_onto_code` and `_onto_term` are both filled is skipped, so manual fixes and earlier results survive a re-run. Use `--overwrite` to redo them.
- **Empty / NA source cells are skipped** and their result cells are left as they are.
- Cells with several terms (with `--split` / `--eth-split` / `--drug-split`) get results joined with ` | `.
- Add `--status-cols` to also write `<column>_match_status`. It is off by default; the status of every term is always in `*_terms.csv`.

The output always uses the `_onto_code` / `_onto_term` naming that `load_data.py` expects.

## What is left untouched

- **Source columns** (`Phenotype`, `Ethnicity`, `Drug_Name` …) are never changed. Values such as `NA`, `None` or a trailing space are kept exactly as written. The script checks this before saving and stops without writing if a source column has changed.
- **Excel files:** the script edits a copy of your workbook and writes only the result columns. Every other cell, formula, format and sheet is kept. `.xlsm` files keep their macros and extension.
- **CSV/TSV files:** every cell is read as text and written back as read. TSV input is written as TSV.
- **Your original input file is never modified.** Results go to `output/`.

## Why `--ontology phenotype=mondo,doid`?

The default ontologies for phenotype columns are `efo, mondo, hp, doid`. The Gen2Phen curation sheets have disease names (Breast Cancer, Ischemic Stroke) in the `Phenotype` column — not HPO phenotype terms like "Abnormal gait". Restricting to `mondo,doid` avoids irrelevant HPO and EFO matches.

## Choosing ontologies for ethnicity

`--ontology ethnicity=...` sets which ontologies are searched for ethnicity columns and in what order. The value after `=` is the full list: only those ontologies are searched, and the first one listed wins when more than one has a match.

| Option | Searches | Use when |
|---|---|---|
| `--ontology ethnicity=afpo` | AfPO only | Your data covers African populations and you want AfPO IDs only |
| `--ontology ethnicity=afpo,hancestro` | AfPO first, HANCESTRO as fallback | Mostly African populations, but some non-African ones too |
| `--ontology ethnicity=hancestro` | HANCESTRO only | You want HANCESTRO IDs only |
| *(not given)* | HANCESTRO first, then AfPO | General ancestry data |

**Using AfPO only:**

```bash
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"
```

With `afpo` alone, terms that exist only in HANCESTRO (e.g. "European") come back `unmatched` and appear in `*_review.csv`. If you need them, look up the ID on [OLS](https://www.ebi.ac.uk/ols4/) and add it to `mappings.csv`:

```csv
type,input_term,id,label
ethnicity,European,HANCESTRO:XXXX,European
```

Replace `HANCESTRO:XXXX` with the real ID.

The same rule applies to the other types: `--ontology phenotype=mondo` searches MONDO only, and `--ontology drug=chebi` searches ChEBI only.

## Why `--pheno-cols` and `--eth-cols`?

The auto-detection matches column headers by keyword. Headers containing words like `diagnos` or `disease` are treated as phenotype columns. This means columns like `Mean_Age_at_Diagnosis` or `Age_at_diagnosis` get picked up incorrectly — the script tries to resolve age values like "45" as diseases, and adds result columns for them.

Always specify your columns explicitly for Gen2Phen files:

```bash
--pheno-cols "Phenotype" --eth-cols "Ethnicity"
```

## Options

| Option | What it does | Default |
|---|---|---|
| `--gwas auto` | Download and use GWAS Catalog trait mappings | off |
| `--gwas off` | Disable GWAS lookup | — |
| `--gwas FILE` | Use a local GWAS trait mappings TSV | — |
| `--ontology TYPE=ONT,ONT` | Set ontologies per type (repeatable) | phenotype=efo,mondo,hp,doid / ethnicity=hancestro,afpo / drug=chebi |
| `--mappings FILE` | Manual override CSV | none |
| `--pheno-cols COLS` | Specify phenotype columns (comma-separated) | auto-detected |
| `--eth-cols COLS` | Specify ethnicity columns (comma-separated) | auto-detected |
| `--drug-cols COLS` | Specify drug columns (comma-separated) | auto-detected |
| `--split SEP` | Split multi-term phenotype cells | off |
| `--eth-split SEP` | Split multi-term ethnicity cells | off |
| `--drug-split SEP` | Split multi-term drug cells | off |
| `--overwrite` | Replace results already in the `_onto_code` / `_onto_term` columns | off (existing results kept) |
| `--status-cols` | Also write `<column>_match_status` columns | off |
| `--sheet NAME` | Excel sheet name | first sheet |
| `--workers N` | Parallel OLS requests | 4 |
| `--outdir DIR` | Output directory | `output/` |
| `--no-fuzzy` | Disable fuzzy matching | fuzzy on |
| `--no-rescue` | Disable MeSH-style rewrites | rescue on |
| `--fuzzy-cutoff N` | Fuzzy threshold, 0–1 | 0.88 |

## Examples

```bash
# Gen2Phen recommended command (phenotype + ethnicity)
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"

# With drug column
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --ontology drug=chebi \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --drug-cols "Drug_Name"

# Drug column only (no phenotype or ethnicity)
python3 resolve_csv.py samples/drugs.xlsx \
  --drug-cols "Drug_Name"

# With manual mappings
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --mappings mappings.csv

# Redo every row, replacing results already in the file
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --mappings mappings.csv \
  --overwrite

# Also write match status columns
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --status-cols

# Split ethnicity cells on comma (e.g. "Yoruba, Igbo")
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity" \
  --eth-split ","

# No fuzzy matching, strict only
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --no-fuzzy \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"

# Use all default ontologies
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"
```

## Reviewing results

| Status | Meaning | What to do |
|---|---|---|
| `mapped` | From your mappings file | Usually correct |
| `gwas` | Single GWAS Catalog match | Usually correct |
| `gwas_multi` | Multiple GWAS matches | **Review** — pick the right one |
| `exact` | Exact OLS label match | Correct |
| `normalized` | OLS match after text normalisation | Usually correct |
| `synonym` | OLS synonym match | Usually correct |
| `rescued` | MeSH rewrite found a match | **Review** the rewrite |
| `fuzzy` | Best fuzzy candidate above cutoff | **Review every one** |
| `pgx_statement` | Pharmacogenomic sentence, not a term | Skipped intentionally |
| `unmatched` | No match found | Fix spelling, try other ontologies, or add to mappings |
| `error` | OLS unreachable | Re-run; cached results reused |

`*_terms.csv` and `*_review.csv` list only the terms looked up in that run. Terms in rows that were kept (because they already had results) are not listed.

## Mappings file

Create `mappings.csv` for manual overrides:

```csv
type,input_term,id,label
phenotype,Breast Cancer,MONDO:0007254,breast cancer
phenotype,Breast & Ovarian Cancer,MONDO:0007254; MONDO:0005140,breast cancer; ovarian cancer
ethnicity,Mixed African,HANCESTRO:0005,African
drug,Warfarin,CHEBI:10033,warfarin
drug,Panadol,CHEBI:46195,acetaminophen
```

- `type`: `phenotype`, `ethnicity` or `drug` (leave empty to match any type)
- `input_term`: matched case-insensitively, so one row covers `Breast Cancer` and `breast cancer`
- For combined terms, separate multiple IDs and labels with `; `
- Mapped terms get status `mapped` and skip OLS entirely
- The file is read on each run — add entries as you review results
- ChEBI contains chemical entities, not trade names. Brand names like `Panadol` need a mapping to their generic name

## Empty / NA cells

These values are treated as empty and not looked up (case-insensitive). The source cell itself is kept as written:

`""`, `NA`, `N/A`, `N.A.`, `NaN`, `None`, `Null`, `Nil`, `-`, `--`, `#N/A`, `NR`, `Not reported`, `Unknown`, `Not available`, `Not applicable`

## Caching

OLS lookups are cached in `.ols_cache_v3.json`. Re-running the same file skips already-resolved terms. Delete the cache to force fresh lookups.

The GWAS Catalog (`gwas-catalog-trait-mappings.tsv`) is downloaded once with `--gwas auto` and reused. Delete it to re-download.

## Supported files

| Extension | Read as | Written as |
|---|---|---|
| `.csv` | Comma-separated | `.csv` |
| `.tsv`, `.txt` | Tab-separated | same extension, tab-separated |
| `.xlsx`, `.xlsm` | Excel (first sheet by default) | same extension, original workbook with only result columns changed |
| `.xls` | Old Excel (needs `xlrd`) | new `.xlsx` — formatting not kept |

## Workflow for Gen2Phen

```text
1. Place raw curation sheets in samples/
2. Run resolve_csv.py with --gwas auto, explicit columns, and appropriate ontologies
3. Review the _review.csv — fix unmatched and fuzzy terms
4. Add manual fixes to mappings.csv
5. Re-run on the original file to apply fixes (or use --overwrite)
6. Copy *_resolved.xlsx to Gen2Phen/import_csv/
7. Run: python manage.py load_data
```

## Notes

- Lookups use the live EBI OLS4 API — internet required
- Each unique term is looked up once per run
- Results may change as ontologies are updated
- The first ontology listed in `--ontology` is preferred when multiple return a match
- Source columns are never changed; only the `_onto_code` / `_onto_term` (and optional `_match_status`) columns are written
- Your original input file is never modified
- ChEBI contains chemical entities, not trade names — brand names may need manual mappings
- Drug columns skip GWAS lookup and MeSH rewrites (those are phenotype-specific features)