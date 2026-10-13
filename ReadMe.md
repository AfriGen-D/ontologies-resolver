# OLS CSV resolver

`resolve_csv.py` resolves terms live from the EBI OLS4 API using Python 3.8+ standard library only (plus `openpyxl` if you give it Excel files). Drug terms use ChEBI; phenotype terms use EFO, HP, and MONDO. Matching is attempted in this order: exact label, exact synonym, then fuzzy candidate matching. No result table is hardcoded.

## Layout

```text
gen2phen-resolv/
├── resolve_csv.py
├── README.md
├── samples/        # put input files here (optional)
└── output/         # created automatically
```

## Setup (one time)

You need Python 3.8 or newer. For `.xlsx` input you also need `openpyxl`. Using a virtual environment is recommended; follow the official guides rather than a copy here:

- Creating and activating a virtual environment: https://packaging.python.org/en/latest/guides/installing-using-pip-and-virtual-environments/
- Python tutorial, virtual environments and packages: https://docs.python.org/3/tutorial/venv.html
- `venv` module reference: https://docs.python.org/3/library/venv.html
- Download Python: https://www.python.org/downloads/

Then, with the environment active:

```bash
pip install openpyxl
```

CSV and TSV files need nothing extra.

## Running it

A bare file name is looked up in `samples/`. A full path to a file anywhere also works.

```bash
python3 resolve_csv.py drugs.csv
python3 resolve_csv.py patients.xlsx
python3 resolve_csv.py /path/to/clinic_export.tsv
```

On Windows use `python` instead of `python3`.

### Drugs only vs mixed files

The script reads the header row and picks columns by keyword:

| header contains | treated as | ontologies searched |
|---|---|---|
| `drug`, `medication` | drug | ChEBI |
| `phenotype`, `disease`, `condition`, `ethnicity` | phenotype | EFO, HP, MONDO |

- **A file with drugs only** (for example a `Drug` column): only ChEBI is searched.
- **A file with drugs and phenotypes** (for example `Drug`, `Phenotype`, `Disease`): each column goes to the right ontologies automatically. No extra flag is needed.

The script prints the detected columns before it starts. Check that line to confirm it found the ones you expected. If no column matches, the script stops with a message; rename your headers to include one of the keywords above.

## Options

| option | what it does |
|---|---|
| `--no-fuzzy` | Exact label and exact synonym matching only. Good for a quick, conservative check run. |
| `--overwrite` | Replace existing `_onto_code` / `_onto_term` values. Without it, filled-in rows are kept, so your manual fixes survive a re-run. |
| `--ontology TYPE=ONT,ONT` | Override ontologies for a type. Repeatable. |

Examples:

```bash
python3 resolve_csv.py patients.xlsx --no-fuzzy
python3 resolve_csv.py patients.xlsx --ontology phenotype=hp,mondo,efo
python3 resolve_csv.py patients.xlsx --ontology phenotype=hp --ontology drug=chebi
python3 resolve_csv.py patients.xlsx --overwrite
```

Run `python3 resolve_csv.py --help` to see every option.

## Output files

Outputs go to `output/`. Names use the input file's name plus a timestamp (`YYYYMMDD_HHMMSS`) taken once per run, so both files share it and earlier runs are never overwritten.

| file | what it is |
|---|---|
| `<input>_resolved_<timestamp>.<ext>` | Your input with `<column>_onto_code` and `<column>_onto_term` columns added. It keeps the input's file type. |
| `<input>_terms_<timestamp>.csv` | Review table: one row per unique term with its type, status, ontology, ID, label and synonyms. |

Examples:

| input | outputs |
|---|---|
| `drugs.csv` | `drugs_resolved_20261013_181300.csv`, `drugs_terms_20261013_181300.csv` |
| `patients.xlsx` | `patients_resolved_20261013_181300.xlsx`, `patients_terms_20261013_181300.csv` |
| `clinic_export.tsv` | `clinic_export_resolved_20261013_181300.tsv`, `clinic_export_terms_20261013_181300.csv` |

Your original input file is never changed.

## Reviewing results

Open the `_terms_` file and filter the `status` column:

| status | meaning | action |
|---|---|---|
| `matched` | exact label match | none normally |
| `synonym` | exact synonym match | none normally |
| `fuzzy` | closest candidate, not exact | **check every one** |
| `unmatched` | nothing found | fix spelling, try other ontologies, or map by hand |

Check every `fuzzy` row. A misspelled drug can fuzzy-match a different drug, so confirm the chosen term means what your input meant.

## Typical workflow

1. Put your file in `samples/`.
2. Run a conservative pass: `python3 resolve_csv.py file.xlsx --no-fuzzy`.
3. Run the full pass: `python3 resolve_csv.py file.xlsx`.
4. Review the `_terms_` file, paying attention to `fuzzy` and `unmatched`.
5. Correct your input and re-run. Existing values are kept unless you add `--overwrite`.

## Notes

- Lookups go to the live OLS4 API, so you need an internet connection and large files take time. Each unique term is looked up once per run.
- Results can change as the ontologies are updated; the timestamped outputs let you compare runs.