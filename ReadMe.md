# OLS CSV resolver

`resolve_csv.py` resolves terms live from the EBI OLS4 API using Python 3.8+ standard library only (plus `openpyxl` if you give it Excel files). Drug terms use ChEBI; phenotype terms use HPO; disease terms use MONDO and/or DOID; ancestry/ethnicity terms use AfPO and/or HANCESTRO. You choose the disease and ancestry ontologies on the command line. Matching is attempted in this order: your mapping file, exact label, exact synonym, splitting of combined terms (`Breast & Ovarian Cancer`), then fuzzy candidate matching. No result table is hardcoded.

## Layout

```text
gen2phen-resolv/
├── resolve_csv.py
├── README.md
├── mappings.csv    # your own term -> code decisions (optional)
├── samples/        # put input files here (optional)
└── output/         # created automatically
```

`samples/` and `output/` are always the folders next to `resolve_csv.py`, so the script works the same whichever directory you run it from.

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

## Supported files

| extension | read as |
|---|---|
| `.csv` | comma-separated |
| `.tsv`, `.txt` | tab-separated |
| `.xlsx` | Excel, first (active) sheet |

Old `.xls` files are not supported; save them as `.xlsx` first.

## Running it

A bare file name is looked up in `samples/`. A full path to a file anywhere also works.

```bash
python3 resolve_csv.py drugs.csv
python3 resolve_csv.py patients.xlsx
python3 resolve_csv.py /path/to/clinic_export.tsv
```

On Windows use `python` instead of `python3`.

### Which option goes with which column

Each kind of column has its own command-line option for choosing ontologies. The option name is the **type**, not the column name: `--ancestry` is the option for your **Ethnicity** column.

| your column | type | option | choices | default (no option given) |
|---|---|---|---|---|
| `Phenotype` | phenotype | `--phenotype` | `hp` (HPO; `hpo` also works) | `hp` |
| `Ethnicity` (or `Ancestry`) | ancestry | `--ancestry` | `afpo`, `hancestro` (`ancestral` also works), or both | `afpo` |
| `Disease` (or `Condition`, `Diagnosis`) | disease | `--disease` | `mondo`, `doid`, or both | `mondo` |
| `Drug` (or `Medication`, `Medicine`) | drug | `--drug` | `chebi` | `chebi` |

With two ontologies, separate them with a comma. **The first one goes first**: `afpo,hancestro` searches AfPO, then HANCESTRO.

Examples for a file with `Phenotype` and `Ethnicity` columns:

```bash
# Phenotype -> HPO, Ethnicity -> AfPO (defaults, no options)
python3 resolve_csv.py samples/your_file.xlsx

# Phenotype -> HPO, Ethnicity -> HANCESTRO only
python3 resolve_csv.py samples/your_file.xlsx --ancestry hancestro

# Phenotype -> HPO, Ethnicity -> AfPO first, then HANCESTRO
python3 resolve_csv.py samples/your_file.xlsx --ancestry afpo,hancestro

# Phenotype -> HPO, Ethnicity -> HANCESTRO first, then AfPO
python3 resolve_csv.py samples/your_file.xlsx --ancestry hancestro,afpo

# Same, writing the phenotype choice out explicitly
python3 resolve_csv.py samples/your_file.xlsx --phenotype hp --ancestry afpo,hancestro

# Phenotype -> MONDO instead of HPO (see "Using MONDO (or DOID) for the Phenotype column" below)
python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry" --disease mondo --ancestry afpo,hancestro
```

Always check the first lines of the run, which show the ontologies actually used for each column:

```text
[phenotype] Phenotype -> HP  => Phenotype_onto_code / Phenotype_onto_term
[ancestry] Ethnicity -> AFPO, HANCESTRO  => Ethnicity_onto_code / Ethnicity_onto_term
```

If an ethnicity such as `Jewish Israeli` comes back `unmatched` with the default, it is probably not in AfPO (which covers African populations). Run again with `--ancestry afpo,hancestro`.

### How columns are picked

The script reads the header row and picks columns by **whole word** (case-insensitive; `Drug name`, `drug_name` and `drugName` all count):

| header contains the word | treated as | default ontology | can be changed with |
|---|---|---|---|
| `drug`, `medication`, `medicine` (or plurals) | drug | ChEBI | `--drug` (only `chebi` for now) |
| `phenotype` (or plural) | phenotype | HPO | `--phenotype` (only `hp` for now) |
| `disease`, `condition`, `diagnosis` (or plurals) | disease | MONDO | `--disease` |
| `ethnicity`, `ancestry` | ancestry | AfPO | `--ancestry` |

Headers that also contain a descriptive word such as `dose`, `dosage`, `date`, `start`, `onset`, `age`, `id`, `code`, `route`, `frequency`, `unit`, `status` or `notes` are skipped, so `Drug dose`, `drug_start_date` and `Disease onset age` are not looked up.

- **A file with drugs only** (for example a `Drug` column): only ChEBI is searched.
- **A file with mixed columns** (for example `Drug`, `Phenotype`, `Disease`, `Ethnicity`): each column goes to the right ontologies automatically.

The script prints the detected columns and the ontologies it will use before it starts. Check that line to confirm it found the ones you expected. If detection gets it wrong, name the columns yourself with `--column` (see below); this replaces automatic detection completely.

### Choosing ontologies on the command line

Diseases and ancestry each have two ontologies to choose from. Give one, or both separated by a comma. **When you give two, the first one goes first**: it is searched first, and its match is used if both ontologies have one. The second ontology is only used when the first has no exact match, or when its fuzzy candidate is closer.

| type | option | choices | default |
|---|---|---|---|
| disease | `--disease` | `mondo`, `doid` | `mondo` |
| ancestry | `--ancestry` | `afpo`, `hancestro` (`ancestral` also works) | `afpo` |
| phenotype | `--phenotype` | `hp` (`hpo` also works) | `hp` |
| drug | `--drug` | `chebi` | `chebi` |

```bash
# diseases: MONDO only (default)
python3 resolve_csv.py patients.xlsx

# diseases: DOID only
python3 resolve_csv.py patients.xlsx --disease doid

# diseases: both, MONDO first
python3 resolve_csv.py patients.xlsx --disease mondo,doid

# diseases: both, DOID first
python3 resolve_csv.py patients.xlsx --disease doid,mondo

# ancestry: HANCESTRO only
python3 resolve_csv.py patients.xlsx --ancestry hancestro

# ancestry: both, AfPO first
python3 resolve_csv.py patients.xlsx --ancestry afpo,hancestro

# combine them
python3 resolve_csv.py patients.xlsx --disease doid,mondo --ancestry hancestro,afpo
```

Any other value stops the script with a message listing the allowed choices. To allow more ontologies later, add their OLS IDs to `ALLOWED_ONTOLOGIES` near the top of `resolve_csv.py` (and change `DEFAULT_ONTOLOGIES` if you want a different default).

### Using MONDO (or DOID) for the Phenotype column

**Yes, you can use MONDO for phenotypes.** By default the `Phenotype` column is resolved against HPO. Use MONDO when the values in that column are really disease names (for example `Nasopharyngeal carcinoma`, which is not in HPO).

#### How it works

There is no `--phenotype mondo` option. Instead you tell the script to treat the `Phenotype` column as a **disease** column. Disease columns use the `--disease` ontologies (MONDO by default, or DOID). This takes two things on the command line:

1. `--column "Phenotype=disease"`: treat the Phenotype column as a disease column, so it uses MONDO.
2. `--column "Ethnicity=ancestry"`: keep resolving the Ethnicity column. **This is required.** As soon as you use `--column`, automatic column detection is switched off, so any column you do not list is **not** resolved.

You can then add `--disease` to choose MONDO, DOID or both, and `--ancestry` to choose the ethnicity ontologies, as usual.

#### Every phenotype choice, with the exact command

| Phenotype column resolved against | command |
|---|---|
| **HPO** (default) | `python3 resolve_csv.py samples/your_file.xlsx` |
| **MONDO** | `python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry"` |
| **MONDO**, written out explicitly | `python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry" --disease mondo` |
| **DOID** | `python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry" --disease doid` |
| **MONDO first, then DOID** | `python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry" --disease mondo,doid` |
| **DOID first, then MONDO** | `python3 resolve_csv.py samples/your_file.xlsx --column "Phenotype=disease" --column "Ethnicity=ancestry" --disease doid,mondo` |
| **HPO first, then MONDO** | Needs a one-line code change, see [below](#hpo-and-mondo-on-the-same-column) |

Add `--ancestry ...` to any of these to choose the Ethnicity ontologies, for example:

```bash
# Phenotype -> MONDO; Ethnicity -> AfPO first, then HANCESTRO
python3 resolve_csv.py samples/your_file.xlsx \
  --column "Phenotype=disease" \
  --column "Ethnicity=ancestry" \
  --disease mondo \
  --ancestry afpo,hancestro
```

#### Check it worked

Before any lookups, the script prints which ontology each column uses. With MONDO for phenotypes you should see `[disease]` and `MONDO` on the Phenotype line:

```text
Detected columns:
  [disease] Phenotype -> MONDO  => Phenotype_onto_code / Phenotype_onto_term
  [ancestry] Ethnicity -> AFPO, HANCESTRO  => Ethnicity_onto_code / Ethnicity_onto_term
```

If the Phenotype line still says `[phenotype] Phenotype -> HP`, the `--column "Phenotype=disease"` option was not given. If there is no Ethnicity line, you left out `--column "Ethnicity=ancestry"`.

#### Where the results go

The MONDO codes and labels are written to the **same** columns as before: `Phenotype_onto_code` and `Phenotype_onto_term`. Nothing new is added to your file. In the `_terms_` review file these rows have type `disease` and ontology `mondo`.

#### Before you run

- **Start from your original file in `samples/`.** If you run on a resolved file that already holds HPO codes, those rows are kept unless you add `--overwrite`.
- **Column names are your header names.** If your file uses `Phenotype_Disease` instead of `Phenotype`, write `--column "Phenotype_Disease=disease"`.
- **Compare before deciding.** Run once with the default (HPO) and once with MONDO, then compare the two `_terms_` files to see which gives better matches for your data. Each run writes new timestamped files, so nothing is overwritten.

#### What does not work

| you type | what happens |
|---|---|
| `--phenotype mondo` | Stops with: `--phenotype: 'mondo' is not allowed. Choose from: hp`. The phenotype option only allows HPO for now. |
| `--disease mondo` on its own | Does nothing for your Phenotype column: it only applies to columns of type `disease`, and your file has no `Disease` column. Add `--column "Phenotype=disease"`. |
| `--column "Phenotype=disease"` without `--column "Ethnicity=ancestry"` | Phenotype is resolved with MONDO, but Ethnicity is **not resolved at all**. |

#### HPO and MONDO on the same column

To search HPO first and fall back to MONDO (or the other way round) within one column, allow MONDO for phenotypes by changing one line in `ALLOWED_ONTOLOGIES` near the top of `resolve_csv.py`:

```python
"phenotype": ["hp", "mondo"],
```

Then no `--column` options are needed:

```bash
python3 resolve_csv.py samples/your_file.xlsx --phenotype hp,mondo      # HPO first, then MONDO
python3 resolve_csv.py samples/your_file.xlsx --phenotype mondo,hp      # MONDO first, then HPO
python3 resolve_csv.py samples/your_file.xlsx --phenotype mondo         # MONDO only
```

The `ontology` column in the `_terms_` file shows which ontology each match came from, and the codes carry their prefix (`HP:` or `MONDO:`).

## Options

| option | what it does |
|---|---|
| `--no-fuzzy` | Exact label and exact synonym matching only. Good for a quick, conservative check run. |
| `--overwrite` | Re-resolve rows that already have `_onto_code` / `_onto_term` values. Rows that now come back `unmatched` are cleared. Without it, filled-in rows are kept, so your manual fixes survive a re-run. |
| `--disease ONT[,ONT]` | Disease ontologies: `mondo`, `doid`, or both. First one goes first. |
| `--ancestry ONT[,ONT]` | Ancestry ontologies: `afpo`, `hancestro`, or both. First one goes first. |
| `--phenotype ONT` | Phenotype ontology (currently only `hp`). |
| `--drug ONT` | Drug ontology (currently only `chebi`). |
| `--column NAME=TYPE` | Use column `NAME` as `TYPE` (`drug`, `phenotype`, `disease`, `ancestry`) instead of automatic detection. Repeatable. |
| `--map FILE` | Use this mapping file instead of `mappings.csv` next to the script. |
| `--no-map` | Ignore the mapping file. |
| `--no-split` | Don't split combined terms like `Breast & Ovarian Cancer`. |
| `--into NAME=PREFIX` | Write results for column `NAME` into `PREFIX_onto_code` / `PREFIX_onto_term`. Only needed when the automatic choice (see [Where results are written](#where-results-are-written)) is wrong. Repeatable. |

Examples:

```bash
python3 resolve_csv.py patients.xlsx --no-fuzzy
python3 resolve_csv.py patients.xlsx --overwrite
python3 resolve_csv.py patients.xlsx --disease doid,mondo --ancestry afpo,hancestro
python3 resolve_csv.py export.csv --column "Dx=disease" --column "Rx=drug" --column "Population=ancestry"
```

Run `python3 resolve_csv.py --help` to see every option.

## Where results are written

For each term column the script looks for an existing pair of `_onto_code` / `_onto_term` columns, so it fills the columns your file (and database) already has:

1. It tries the full column name: `Phenotype` → `Phenotype_onto_code` / `Phenotype_onto_term`, and `Ethnicity` → `Ethnicity_onto_code` / `Ethnicity_onto_term`.
2. If that pair doesn't exist, it tries shorter names, cutting at each `_`: for example `Phenotype_Main` → `Phenotype_onto_code` / `Phenotype_onto_term`.
3. If no pair exists at all, it adds new `<column>_onto_code` / `<column>_onto_term` columns at the end.

The start-of-run line shows where each column will go:

```text
[phenotype] Phenotype -> HP  => Phenotype_onto_code / Phenotype_onto_term
[ancestry] Ethnicity -> AFPO  => Ethnicity_onto_code / Ethnicity_onto_term
```

To send results somewhere else, use `--into`, for example `--into "Phenotype=Clinical"` writes to `Clinical_onto_code` / `Clinical_onto_term`. If two term columns would write to the same pair, the script stops and asks you to separate them with `--into`.

### Example: breast cancer curation sheet

A file with `Phenotype`, `Phenotype_onto_code`, `Phenotype_onto_term`, `Ethnicity`, `Ethnicity_onto_code` and `Ethnicity_onto_term` columns needs no options:

```bash
python3 resolve_csv.py breast_cancer.xlsx
```

`Phenotype` is resolved against HPO into `Phenotype_onto_code` / `Phenotype_onto_term`, and `Ethnicity` against AfPO into `Ethnicity_onto_code` / `Ethnicity_onto_term`. Rows where `Ethnicity` is `NA` are skipped and their ethnicity code columns stay empty. In the Excel output, the header styling and the other columns are unchanged. Columns such as `Mean_Age_at_Diagnosis` and `Age_at_diagnosis` are skipped because they contain `age`. Codes such as `HP:0003002` are short, so they fit `CharField(max_length=500)` fields.

## Output files

Outputs go to `output/`. Names use the input file's name plus a timestamp (`YYYYMMDD_HHMMSS`) taken once per run, so both files share it and earlier runs are never overwritten.

| file | what it is |
|---|---|
| `<input>_resolved_<timestamp>.<ext>` | Your input with the `_onto_code` / `_onto_term` columns filled in (existing ones reused, new ones added only if missing). It keeps the input's file type. For Excel, other sheets, formatting, dates and numbers are kept as they were. |
| `<input>_terms_<timestamp>.csv` | Review table: one row per unique term with its type, status, match score, ontology, ID, label, synonyms and any error note. |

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
| `mapped` | taken from your mapping file | none |
| `matched` | exact label match (ignoring case and extra spaces) | none normally |
| `synonym` | exact synonym match | none normally |
| `fuzzy` | closest candidate, not exact; `score` shows how close (0.80–0.99) | **check every one** |
| `split` | combined term, each part resolved; codes joined with `; ` | check the parts in `note` |
| `unmatched` | nothing found (for a split term, at least one part failed) | fix spelling, try other ontologies, or add it to the mapping file |
| `error` | OLS could not be reached; the `note` column says why | re-run later; these cells were left unchanged |

Check every `fuzzy` row. A misspelled drug can fuzzy-match a different drug, so confirm the chosen term means what your input meant.

### Empty and `NA` cells

Cells that mean "no data" are skipped. They are never sent to OLS, and their `_onto_code` / `_onto_term` cells stay empty (they arrive as `NULL` in a Django field with `null=True`). These values count as no data, ignoring case: `NA`, `N/A`, `NaN`, `None`, `Null`, `Nil`, `-`, `--`, `?`, `Unknown`, `Not known`, `Not reported`, `Not available`, `Not applicable`, `Not specified`, `Unspecified`, `NR`, `ND`, `Not done`, `Missing`. The summary shows how many were skipped per column, for example `Skipped 18 empty/NA cell(s) in Ethnicity`. To change the list, edit `MISSING_VALUES` near the top of `resolve_csv.py`.

### Combined terms (`Breast & Ovarian Cancer`)

A cell can hold more than one condition, such as `Breast & Ovarian Cancer`. These are handled in this order:

1. **Mapping file:** if the term is in `mappings.csv`, your code is used and OLS is not asked. See [Mapping file](#mapping-file).
2. **Exact match on the whole term:** if an ontology has the full name (for example `Hand and foot syndrome`), that wins and nothing is split.
3. **Automatic split:** otherwise the term is split on `&`, `and`, `;`, `/` or `+`. A shared last word is carried over, so `Breast & Ovarian Cancer` becomes `Breast Cancer` + `Ovarian Cancer`, and `Breast/Ovarian/Endometrial Cancer` becomes three terms. Each part is resolved on its own, and the codes and labels are written together, separated by `; `:

   | Phenotype | Phenotype_onto_code | Phenotype_onto_term |
   |---|---|---|
   | Breast & Ovarian Cancer | `HP:0003002; HP:0100615` | `Breast carcinoma; Ovarian neoplasm` |

   The `_terms_` file marks these `split`. Its `note` column shows the parts and how each was matched.
4. **If any part has no match, nothing is written** for that cell and it is marked `unmatched`. The `note` column says which part failed, and you can add the term to the mapping file.

Use `--no-split` to turn splitting off.

### Mapping file

`mappings.csv`, next to `resolve_csv.py`, holds your own decisions for terms OLS can't resolve well. It is read automatically on every run, so you decide each combined term once and every file uses it.

```csv
type,input_term,id,label
phenotype,Breast & Ovarian Cancer,<CODE>,<label>
,Breast & Pancreatic Cancer,<CODE 1>; <CODE 2>,<label 1>; <label 2>
```

- `type` is `drug`, `phenotype`, `disease` or `ancestry`. Leave it empty to apply to every type.
- `input_term` is matched ignoring case and extra spaces.
- `id` and `label` are written exactly as given. For several codes, separate them with `; `.
- The columns are the same as in the `_terms_` file, so you can copy a row from there, fix its `id` and `label`, and paste it in. Extra columns are ignored.

Mapped terms are marked `mapped` in the `_terms_` file. Use `--map other.csv` for a different file, or `--no-map` to ignore it.

## Typical workflow

1. Put your file in `samples/`.
2. Run a conservative pass: `python3 resolve_csv.py file.xlsx --no-fuzzy`.
3. Run the full pass: `python3 resolve_csv.py file.xlsx`.
4. Review the `_terms_` file, paying attention to `fuzzy`, `unmatched` and `error`.
5. Correct your input and re-run. Existing values are kept unless you add `--overwrite`.

## Notes

- Lookups go to the live OLS4 API, so you need an internet connection and large files take time. Each unique term is looked up once per run (one exact request per ontology, plus one fuzzy request).
- Only terms an ontology defines itself are returned, not ones it imports. For example, if AfPO reuses a HANCESTRO term, it is only found when `hancestro` is in your `--ancestry` list.
- ChEBI holds chemical entities, not trade names. Brand names (for example `Panadol`) will usually come back `unmatched` or as a weak fuzzy match; use generic names where possible.
- Results can change as the ontologies are updated; the timestamped outputs let you compare runs.