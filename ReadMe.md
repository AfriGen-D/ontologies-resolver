# gen2phen-resolv — Ontology Resolver

Resolves phenotype and ethnicity terms to ontology IDs using the EBI OLS4 API and the GWAS Catalog.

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

Pharmacogenomic sentences (e.g. "is associated with decreased dose of warfarin") are tagged `pgx_statement` and skipped.

## Requirements

```bash
pip install pandas requests openpyxl
```

## Layout

```text
gen2phen-resolv/
├── resolve_csv.py
├── README.md
├── mappings.csv                        # manual overrides (optional)
├── .ols_cache_v3.json                  # OLS cache (auto-created)
├── gwas-catalog-trait-mappings.tsv      # auto-downloaded with --gwas auto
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

**Cancer file:**

```bash
python3 resolve_csv.py samples/clinphen_cancer_oct_2026.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro
```

**CVD file:**

```bash
python3 resolve_csv.py samples/clinphen_cvd_oct_2026.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro
```

### 3. Check the output

```bash
ls output/
```

Three files per run:

| File | What it is |
|---|---|
| `*_resolved.xlsx` | Your file with ontology columns filled |
| `*_terms.csv` | Every unique term and its match result |
| `*_review.csv` | Only terms needing review |

### 4. Review and fix

Open `*_review.csv`. Fix any `fuzzy`, `unmatched` or `rescued` terms by either correcting the source data or adding entries to `mappings.csv`, then re-run.

### 5. Import into Gen2Phen

```bash
cp output/clinphen_cancer_*_resolved*.xlsx ../Gen2Phen/import_csv/
cp output/clinphen_cvd_*_resolved*.xlsx ../Gen2Phen/import_csv/

cd ../Gen2Phen
docker compose exec djangoapp python manage.py load_data --dry-run   # check first
docker compose exec djangoapp python manage.py load_data             # import
```

## What columns does it read and write?

The script auto-detects columns by keyword in the header:

| Header contains | Treated as | Default ontologies |
|---|---|---|
| `phenotype`, `trait`, `disease`, `condition`, `outcome`, `diagnos` | phenotype | `efo, mondo, hp, doid` |
| `ethnic`, `ancestr`, `race` | ethnicity | `hancestro, afpo` |

For each detected column, three output columns are used:

```
Phenotype       →  Phenotype_onto_code, Phenotype_onto_term, Phenotype_match_status
Ethnicity       →  Ethnicity_onto_code, Ethnicity_onto_term, Ethnicity_match_status
```

If those columns already exist in your file, they are filled in place. If they don't exist, they are created. The output always uses the `_onto_code` / `_onto_term` naming that `load_data.py` expects.

## Why `--ontology phenotype=mondo,doid`?

The default ontologies for phenotype columns are `efo, mondo, hp, doid`. The Gen2Phen curation sheets have disease names (Breast Cancer, Ischemic Stroke) in the `Phenotype` column — not HPO phenotype terms like "Abnormal gait". Restricting to `mondo,doid` avoids irrelevant HPO and EFO matches.

## Options

| Option | What it does | Default |
|---|---|---|
| `--gwas auto` | Download and use GWAS Catalog trait mappings | off |
| `--gwas off` | Disable GWAS lookup | — |
| `--ontology TYPE=ONT,ONT` | Set ontologies per type (repeatable) | phenotype=efo,mondo,hp,doid / ethnicity=hancestro,afpo |
| `--mappings FILE` | Manual override CSV | none |
| `--pheno-cols COLS` | Override phenotype column detection | auto-detected |
| `--eth-cols COLS` | Override ethnicity column detection | auto-detected |
| `--split SEP` | Split multi-term phenotype cells | off |
| `--eth-split SEP` | Split multi-term ethnicity cells | off |
| `--sheet NAME` | Excel sheet name or index | first sheet |
| `--workers N` | Parallel OLS requests | 4 |
| `--outdir DIR` | Output directory | `output/` |
| `--no-fuzzy` | Disable fuzzy matching | fuzzy on |
| `--no-rescue` | Disable MeSH-style rewrites | rescue on |
| `--fuzzy-cutoff N` | Fuzzy threshold, 0–1 | 0.88 |

## Examples

```bash
# Defaults — phenotype=efo,mondo,hp,doid / ethnicity=hancestro,afpo
python3 resolve_csv.py samples/myfile.xlsx --gwas auto

# MONDO + DOID only for phenotypes, AfPO + HANCESTRO for ethnicity
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --ontology phenotype=mondo,doid \
  --ontology ethnicity=afpo,hancestro

# Specify columns explicitly
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --pheno-cols "Phenotype" \
  --eth-cols "Ethnicity"

# Split ethnicity cells on comma (e.g. "Yoruba, Igbo")
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --eth-split ","

# No fuzzy matching, strict only
python3 resolve_csv.py samples/myfile.xlsx --gwas auto --no-fuzzy

# Custom mappings file
python3 resolve_csv.py samples/myfile.xlsx \
  --gwas auto \
  --mappings my_fixes.csv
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

## Mappings file

Create `mappings.csv` for manual overrides:

```csv
type,input_term,id,label
phenotype,Breast & Ovarian Cancer,MONDO:0005812,breast cancer
ethnicity,Mixed African,HANCESTRO:0005,African
```

- `type`: `phenotype` or `ethnicity` (leave empty to match any)
- `input_term`: matched case-insensitively
- Mapped terms get status `mapped` and skip OLS entirely

## Empty / NA cells

These values are treated as empty and skipped (case-insensitive):

`""`, `NA`, `N/A`, `N.A.`, `NaN`, `None`, `Null`, `Nil`, `-`, `--`, `#N/A`, `NR`, `Not reported`, `Unknown`, `Not available`, `Not applicable`

## Caching

OLS lookups are cached in `.ols_cache_v3.json`. Re-running the same file skips already-resolved terms. Delete the cache to force fresh lookups.

The GWAS Catalog (`gwas-catalog-trait-mappings.tsv`) is downloaded once with `--gwas auto` and reused. Delete it to re-download.

## Supported files

| Extension | Read as |
|---|---|
| `.csv` | Comma-separated |
| `.tsv`, `.txt` | Tab-separated |
| `.xlsx`, `.xlsm` | Excel (first sheet by default) |

## Notes

- Lookups use the live EBI OLS4 API — internet required
- Each unique term is looked up once per run
- Results may change as ontologies are updated
- The first ontology listed in `--ontology` is preferred when multiple return a match