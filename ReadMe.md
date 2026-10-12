# OLS CSV resolver

`resolve_csv.py` looks up the drug, phenotype and ethnicity terms in your CSV or TSV file against the EBI OLS4 API. It reports each term's standard name, ontology ID and synonyms. It uses only the Python 3.8+ standard library, and no results are hardcoded.

## Folder structure

```text
gen2phen-resolv/
├── resolve_csv.py      the script
├── README.md           this file
├── samples/            put your input files here
│   ├── 1_drugs.csv
│   ├── 2_phenotypes.csv
│   ├── 3_clinic_export.tsv
│   └── 4_pgx_cohort.csv
└── output/             results appear here (created automatically)
```

## You need

- Python 3.8 or newer (check with `python3 --version`)
- An internet connection

Nothing else to install.

## How to run it

Put your file in `samples/`, open a terminal in the `gen2phen-resolv` folder and run:

```bash
python3 resolve_csv.py 1_drugs.csv
```

You can give a bare file name (looked up in `samples/`) or a full path. CSV and TSV are both accepted, and the delimiter is detected automatically.

## Which columns get resolved

The script reads your column headers and decides what each column holds:

| header contains | resolved as | default ontologies |
|---|---|---|
| `drug`, `medication`, `medicine`, `compound` | drug | ChEBI |
| `phenotype`, `disease`, `condition`, `diagnosis`, `trait` | phenotype | MONDO → HP → EFO |
| `ethnicity`, `ethnic`, `ancestry`, `race` | ethnicity | HANCESTRO |

Every matching column in the file is resolved. If no header matches, the first column is treated as a drug column and the script prints that choice.

## Running different kinds of files

### A file with one kind of term (drugs only)

`1_drugs.csv` has a single drug column. No options are needed:

```bash
python3 resolve_csv.py 1_drugs.csv
```

The script finds one drug column and searches ChEBI. You get one row per unique drug.

### A file with several kinds of term

`4_pgx_cohort.csv` has drug, phenotype and ethnicity columns, for example:

```text
patient_id, medication, diagnosis, ethnicity
```

Run it the same way:

```bash
python3 resolve_csv.py 4_pgx_cohort.csv
```

The script finds all three columns and resolves each one against its own default ontologies. You get a single output file, and its `category` column (`drug`, `phenotype` or `ethnicity`) tells the rows apart.

### Resolving only part of a mixed file

The script has no option to skip a category. To resolve only some columns, make a copy of the file that contains only those columns, or rename the columns you want skipped so their headers no longer match the keywords above (for example, `diagnosis` to `dx_notes`).

## Choosing ontologies

Use `--ontology category=ont1,ont2` to override the defaults. Repeat the flag to set several categories:

```bash
# Phenotypes: search MONDO only
python3 resolve_csv.py 2_phenotypes.csv --ontology phenotype=mondo

# Drugs: ChEBI first, then DRON, then NCIt
python3 resolve_csv.py 1_drugs.csv --ontology drug=chebi,dron,ncit

# Mixed file: set each category separately
python3 resolve_csv.py 4_pgx_cohort.csv --ontology drug=chebi --ontology phenotype=mondo
```

Ontology names are the IDs OLS uses. Check them at https://www.ebi.ac.uk/ols4. A misspelled name causes no error, and every term simply comes back `unmatched`.

### How ontologies are tried

| option | behavior |
|---|---|
| *(default)* | Ontologies are tried in the order listed. The search stops at the first one that has an exact label or synonym match. Later ontologies aren't queried once an exact match is found. If no ontology has an exact match, the best fuzzy candidate is used. |
| `--prefer best` | Takes the most exact match from any listed ontology: exact label first, then exact synonym, then the highest fuzzy score. List order only breaks ties. |
| `--no-fuzzy` | Keeps exact label and exact synonym matches only. Works with either mode. |

```bash
# Exact matches only, MONDO first
python3 resolve_csv.py 2_phenotypes.csv --no-fuzzy

# Most exact match from any ontology, no fuzzy guesses
python3 resolve_csv.py 1_drugs.csv --ontology drug=chebi,dron,ncit --prefer best --no-fuzzy
```

## Other options

- `--workers 6` sets how many terms are looked up in parallel.
- `--output path.csv` sets where the results are written.

Without `--output`, the results go to `output/<inputstem>_YYYYMMDD_HHMMSS_resolved.csv`, next to the script.

## Output columns

`child_term`, `canonical_match`, `ontology_id`, `category`, `synonyms`, `status`

Each unique term appears once per category. Synonyms have their whitespace cleaned and duplicates removed. They don't include the canonical name and are joined with ` | `.

### Example: a file with drugs and phenotypes

Input (`4_pgx_cohort.csv`):

```text
patient_id,medication,diagnosis
P001,Tylenol,Migraine
P002,efavirenze,Type 2 diabetes
P003,Warfarin,Hypertension
P004,efavirenze,Migraine
P005,DB00682,Asthma
```

Output (names, IDs and synonyms are illustrative; real values come from OLS):

```text
child_term,canonical_match,ontology_id,category,synonyms,status
Tylenol,paracetamol,CHEBI:46195,drug,acetaminophen | N-acetyl-p-aminophenol,synonym
efavirenze,efavirenz,CHEBI:119486,drug,Sustiva | Stocrin,fuzzy
Warfarin,warfarin,CHEBI:10033,drug,Coumadin | Jantoven,matched
DB00682,,,drug,,unmatched
Migraine,migraine disorder,MONDO:0005277,phenotype,migraine | migraine headache,synonym
Type 2 diabetes,type 2 diabetes mellitus,MONDO:0005148,phenotype,T2DM | NIDDM,synonym
Hypertension,hypertension,MONDO:0005044,phenotype,high blood pressure | HTN,matched
Asthma,asthma,MONDO:0004979,phenotype,bronchial asthma,matched
```

Things to note:

- **One file, two categories.** Filter on the `category` column in Excel or pandas to split the rows again.
- **Unique terms only.** "Migraine" and "efavirenze" appear in two patient rows each, but they show up once in the output. The output is a lookup table of terms and doesn't carry `patient_id` or any other column from your input.
- **Unmatched rows stay in the file.** `DB00682` is kept with blank match, ID and synonym fields so you can find and fix it by hand.

### Linking results back to your patients

Join the output to your original file on the term. For example, match `medication` to `child_term` with a spreadsheet lookup, or use a pandas merge:

```python
import pandas as pd

patients = pd.read_csv("samples/4_pgx_cohort.csv")
resolved = pd.read_csv("output/4_pgx_cohort_20261012_220000_resolved.csv")

drugs = resolved[resolved["category"] == "drug"]
merged = patients.merge(drugs, left_on="medication", right_on="child_term", how="left")
```

Repeat with `category == "phenotype"` and `left_on="diagnosis"` for the phenotype column.

## Status values

| status | meaning |
|---|---|
| `matched` | The input exactly matches the ontology label. |
| `synonym` | The input exactly matches an ontology synonym. |
| `fuzzy` | The closest candidate passed the fuzzy threshold (0.85). **Check it.** |
| `unmatched` | No acceptable result was found, or the request failed. |

After each run, a summary prints every fuzzy match and every unmatched term. It also warns about failed requests, because those terms may be wrongly marked `unmatched`.

## Notes

- **DrugBank codes** (for example `DB00682`) can't be resolved. OLS doesn't host DrugBank, so these stay `unmatched`.
- **Brand names** are patchy in ChEBI. DRON or NCIt may find drugs that ChEBI misses.
- **Ethnicity:** HANCESTRO describes ancestry, not self-identified ethnicity, so the mapping is an assumption. Labels such as "Hispanic" or "Other" often have no HANCESTRO term. Treat `unmatched` as needing manual mapping. The original value is always kept in `child_term`.
- **Imported terms:** some results come from ontologies that HANCESTRO imports. For example, Yoruba returns `AfPO:0000105`. Keep this in mind if you filter on the `HANCESTRO:` prefix.
- **Network:** every term is looked up live, so large files take time and a dropped connection can produce `unmatched` rows. Re-run if the summary warns about failed requests.

## Quick test

```bash
python3 resolve_csv.py 1_drugs.csv
python3 resolve_csv.py 2_phenotypes.csv
python3 resolve_csv.py 4_pgx_cohort.csv
```

Open the files in `output/` and check the `status` column. Anything marked `fuzzy` or `unmatched` needs a manual look.