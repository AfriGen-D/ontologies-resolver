# Test Plan for resolve_csv.py

Run from `/mnt/user-data/outputs` (the project root that contains `samples/`).
All commands assume `python3 resolve_csv.py …`.

| # | File | Command | What to check |
|---|---|---|---|
| 1 | `samples/t1_fresh.csv` | `python3 resolve_csv.py samples/t1_fresh.csv` | After each of `Drug`, `Phenotype`, `Disease`, `Ethnicity`, the script should insert **5** new columns: `<Col>_onto_code`, `<Col>_onto_term`, `<Col>_onto_parent`, `<Col>_onto_category`, `<Col>_onto_xrefs`. 8 data rows preserved. Real terms (efavirenz, warfarin, clopidogrel, codeine, tamoxifen; seizure, hypertension, wheezing, cough, eczema; asthma, type 2 diabetes mellitus, HIV infection, breast cancer; Yoruba, Zulu, Xhosa, Akan, Igbo) should populate `code`/`term` (and ideally `parent`/`category`/`xrefs`). The misspelling `efavirenze` (row S006) should fall back to fuzzy match or land in `unmatched` in the review CSV. Row S007 has `asthma; hypertension` in Disease — use `--split` to resolve the two terms separately, otherwise it should be reported `unmatched`. The blank row S008 and the `NA` row S006 (Ethnicity=`NA`) must not crash; `NA` is treated as a literal, not missing. |
| 2 | `samples/t2_partial.csv` | `python3 resolve_csv.py samples/t2_partial.csv` | `Drug_onto_code` / `Drug_onto_term` are already present **in the middle** (cols C-D); the script must **reuse them in place** and append `Drug_onto_parent`, `Drug_onto_category`, `Drug_onto_xrefs` immediately after. Prefilled values `CHEBI:119486 efavirenz` (S001) and `CHEBI:10033 warfarin` (S002) must remain unchanged; the other Drug rows get their values filled in. `Phenotype_onto_code` exists but is empty — the script should overwrite/populate it. `Disease` and `Ethnicity` get their 5 new columns appended at the end. |
| 3 | `samples/t3_missing_sources.csv` | `python3 resolve_csv.py samples/t3_missing_sources.csv` | Only `Drug` and `Disease` source columns exist. The script must still emit **empty** `Phenotype_onto_code / _onto_term / _onto_parent / _onto_category / _onto_xrefs` **and** `Ethnicity_onto_code / _onto_term / _onto_parent / _onto_category / _onto_xrefs` so downstream columns stay aligned. Real `Drug`/`Disease` values are resolved. |
| 4 | `samples/t4_no_terms.csv` | `python3 resolve_csv.py samples/t4_no_terms.csv` | No category-keyword columns (no Drug/Phenotype/Disease/Ethnicity). Script should print a warning (e.g. *"No term-like columns detected"*) but still write the resolved file unchanged (same 3 columns, same 8 rows). |
| 5 | `samples/t5_styled.xlsx` | `python3 resolve_csv.py samples/t5_styled.xlsx` | Same expectations as `t2_partial.csv`, plus: yellow/bold header is preserved on the *first* sheet, the formula column `Derived` (= `C{r}&"-"&G{r}`) must remain intact (formula, not value) and the second sheet `Notes` must be passed through untouched (sheet count 2 in output). Column widths roughly preserved. |
| 6 | `samples/t6_tabs.tsv` | `python3 resolve_csv.py samples/t6_tabs.tsv --delimiter tab` | Tab-delimited variant of `t1_fresh.csv`. Same column layout expectations as #1. `--delimiter tab` (or just omitting it because the `.tsv` extension auto-selects tab) must work. |

## Optional flag matrix

| Flag | Try with | Expected effect |
|---|---|---|
| `--ontology disease=mondo,doid` | t1, t2 | Restrict Disease lookups to MONDO + DOID only. |
| `--ontology ancestry=hancestro` | t1 | Override Ethnicity default to HANCESTRO alone (drop AfPO). |
| `--xrefs ICD10CM,MESH` | t1 | Populate `<Col>_onto_xrefs` with those cross-references where the term has them. |
| `--no-details` | t1, t3 | Skip `parent` / `category` / `xrefs` columns and emit only `_onto_code` + `_onto_term`. |
| `--overwrite` | t2 | Replace the prefilled `Drug_onto_code` / `Drug_onto_term` with the freshly fetched values (must still match `CHEBI:119486` / `CHEBI:10033` for S001/S002). |
| `--split` | t1 | Resolve `asthma; hypertension` (S007, Disease) as two separate terms. |
| `--no-fuzzy` | t1 | `efavirenze` (S006) must be `unmatched` (no fuzzy fallback). |

## Validation done by this generator

`build_tests.py` re-reads each produced file after writing and confirms headers,
row counts, styles, and formula presence; results are printed to stdout.
