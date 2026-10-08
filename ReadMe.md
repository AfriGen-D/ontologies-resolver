# resolve_csv.py

Resolve the drugs and phenotypes in a CSV file to standard ontology terms.

Put your CSV in the `samples/` folder, run the script with the file name, and it writes new CSV files to the `output/` folder in which every drug and phenotype has been looked up and expanded. Each value gets a **best match** with its ontology ID, plus **related terms**, **child terms** and **synonyms**, the same grouping as the AGMP search page.

| Type | Looked up in | Through |
| --- | --- | --- |
| Drugs | ChEBI | EBI Ontology Lookup Service (OLS4) |
| Phenotypes / diseases | EFO, MONDO, DOID, HP | EBI Ontology Lookup Service (OLS4) |

Your input file is never changed. Columns that aren't drugs or phenotypes (sample IDs, genes, notes, populations) are copied to the output untouched.

Version 1.5.1.

---

## Folder layout

```text
gen2phen-resolv/
├── resolve_csv.py
├── README.md
├── samples/          ← put your input CSVs here
│   ├── 1_drugs.csv
│   └── ...
└── output/           ← results are written here (created automatically)
    ├── 1_drugs_20261008_214312_resolved.csv
    └── 1_drugs_20261008_214312_drugs.csv
```

Both folders are found relative to the script, so it works whichever directory you run it from. To use other folders, see `--input-dir` and `--output-dir` under [Command-line options](#command-line-options).

---

## Requirements

- **Python 3.8 or newer.** Check with `python3 --version`.
- **Nothing to install.** The script uses only the Python standard library.
- **Internet access** to `www.ebi.ac.uk` over HTTPS.

---

## Quick start

1. Copy your CSV into `samples/`.
2. Run the script with the file name. It looks for the file in `samples/`:
   ```bash
   cd gen2phen-resolv
   python3 resolve_csv.py 1_drugs.csv
   ```
   `.csv` is optional (`python3 resolve_csv.py 1_drugs` works too).
3. Check the detected columns and press Enter, or answer `n` to choose each column's type yourself.
4. Press Enter to accept the remaining defaults, or add `-y` to the command to skip all questions.

Run `python3 resolve_csv.py` on its own to see the usage and the files currently in `samples/`.

Results are written to `output/`, named after your file plus the date and time of the run:

```text
output/1_drugs_20261008_214312_resolved.csv
output/1_drugs_20261008_214312_drugs.csv
```

Every run gets its own date-time stamp, so earlier results are never overwritten.

### Example session

```text
$ python3 resolve_csv.py 1_drugs.csv
resolve_csv 1.5.0 - drugs and phenotypes

1_drugs.csv: 21 rows, 2 columns (comma-separated)
   1) drug_name   e.g. warfarin
   2) note        e.g. generic name - expect exact

Detected:
  drug_name  →  drug
Use these columns? (Y/n): y

Also write a terms file with one row per resolved name? (y/N): n

Output files, in output/:
  1_drugs_20261008_214312_resolved.csv
  1_drugs_20261008_214312_drugs.csv

19 unique values to resolve (19 drugs).
Start? (Y/n): y
[####################] 19/19  ✗ drug: DB00682

Done in 26.4s  (74 requests, 6 from cache)
  Type       Unique  Exact  Synonym  Fuzzy  No match  Errors
  drug           19     14        3      1         1       0

Check this fuzzy match (the input wasn't an exact name or synonym):
  efavirenze  →  efavirenz [CHEBI:119486]
Not matched: DB00682

Wrote output/1_drugs_20261008_214312_resolved.csv  your rows + resolved columns (21 rows, 7 new columns)
Wrote output/1_drugs_20261008_214312_drugs.csv     one row per unique drug (19 rows)
```

Each unique value is looked up once, however many rows repeat it, and matching ignores case. Press Ctrl+C at any time to stop. Nothing is written until the end.

---

## Preparing your CSV

Any CSV with a header row works. Comma, semicolon, tab and pipe separators are detected automatically. Columns are recognised by their header:

| Type | Header contains any of | Values it accepts |
| --- | --- | --- |
| phenotype | phenotype, disease, trait, condition, disorder, diagnosis | Names such as `type 2 diabetes`, `asthma` |
| drug | drug, medication, medicine, compound, chemical | Generic names such as `warfarin`; brand names often work as synonyms |

If your headers are different (e.g. `Rx`, `Dx`), answer the per-column questions, or pass `-c "Rx=drug" -c "Dx=phenotype"`.

- **Several values in one cell**, e.g. `warfarin | aspirin`: the script notices `;` or `|` and offers to split them. Each value is looked up separately.
- **Encoding:** the file must be UTF-8. In Excel, use **Save As → CSV UTF-8**.

---

## Output files

All files are written to `output/`.

| File | One row per | Use it to |
| --- | --- | --- |
| `<name>_drugs.csv` | unique drug | See and check what every drug resolved to: **start here** |
| `<name>_phenotypes.csv` | unique phenotype | The same, for phenotypes |
| `<name>_resolved.csv` | row of your CSV | Keep your data, with the answers beside each drug/phenotype column |
| `<name>_terms.csv` (optional) | resolved name | Filter, count or join to another database by name |

You get a drugs file only if the CSV has a drug column, and a phenotypes file only if it has a phenotype column. The terms file is written only if you answer `y` to its question or pass `-t`.

### What each value resolves to

| Column | What it holds | Example: warfarin |
| --- | --- | --- |
| `match` | How well the input matched (see below) | `exact` |
| `best_match`, `best_match_id` | The term that fits the input best | `warfarin`, `CHEBI:10033` |
| `related_terms` | Other terms the search matched | e.g. salt forms such as warfarin sodium |
| `child_terms` | Narrower terms: salts and enantiomers for drugs, subtypes for diseases | e.g. (R)-warfarin, (S)-warfarin |
| `synonyms` | Other names for the best match | ChEBI's synonyms for warfarin |
| `all_names` | The input plus everything above, de-duplicated | Names to search other data with |

The drug and phenotype lists also have:
- `rows`: how many rows of your CSV contain the value
- `ontology`
- `best_match_iri`: a link to the term
- `name_count`

Related and child terms carry their IDs, e.g. `(R)-warfarin [CHEBI:…]`.

In `_resolved.csv`, each drug or phenotype column is followed by its own resolved columns, e.g. `Drug_match`, `Drug_best_match`, `Drug_best_match_id`, …, `Drug_all_names`. These hold names only, to stay readable; the IDs are in the lists. A cell with several values gets one entry per value, separated by `; `.

The terms file has the columns `category, input, match, relation, name, term_id, ontology, iri, parent`. `relation` is one of: best match, related term, synonym, child term, child term synonym, cross-ontology mapping.

### Match types

| `match` | Meaning | What to do |
| --- | --- | --- |
| `exact` | The input is the term's own name | Nothing |
| `synonym` | The input is a listed synonym, e.g. a brand name | Nothing; `best_match` gives the standard name |
| `fuzzy` | The closest term found, but the input isn't its name or a synonym | Check it; these are listed at the end of the run |
| `no_match` | Nothing found | Check spelling; use the generic drug name |
| `error` | The lookup failed (network or service problem) | Re-run later |
| `empty` | The cell was blank | Nothing |
| `… (incomplete)` | Some lookups failed or the 30-second limit was hit | Re-run, or use `--no-children` |

`all_names` is broad by design: for warfarin it includes salts and stereoisomers. If you need only the drug itself, use `best_match` plus `synonyms`.

---

## Command-line options

Every question has an option, so the script can run unattended:

```text
python3 resolve_csv.py [FILE] [options]
```

| Option | What it does |
| --- | --- |
| `FILE` | **Required.** Input CSV: a file name in `samples/` (e.g. `1_drugs.csv` or `1_drugs`) or any path |
| `-y`, `--yes` | Ask nothing; accept detected columns, the suggested split and defaults |
| `-c`, `--column COL=TYPE` | Column and its type, `drug` or `phenotype`; repeat for each column |
| `-s`, `--split SEP` | Split multi-value cells on `SEP`; `-s ""` turns splitting off |
| `-t`, `--terms` | Also write the terms file |
| `-o`, `--output NAME` | Use a fixed name instead of the date-time stamp, e.g. `-o latest` writes `output/latest_drugs.csv`. A name with a folder (`results/latest`) is used as given. |
| `--input-dir DIR` | Read input CSVs from `DIR` instead of `samples/` |
| `--output-dir DIR` | Write results to `DIR` instead of `output/` (created if missing) |
| `--no-children` | Skip child terms (fewer requests, faster) |
| `--oxo` | Add cross-ontology mappings for phenotypes (MONDO, DOID, MeSH, UMLS) |
| `--no-cache` | Don't read or write the lookup cache |
| `--cache-file PATH` | Use a different cache file |
| `--version`, `--help` | Show the version or all options |

Examples:

```bash
# A file in samples/, no questions, auto-detected columns
python3 resolve_csv.py 1_drugs.csv -y

# Headers the script can't guess, multi-value cells split on |, plus the terms file
python3 resolve_csv.py 3_clinic_export.tsv -y -c Rx=drug -c Dx=phenotype -s "|" -t

# A file elsewhere, results to another folder
python3 resolve_csv.py ~/data/cohort.csv --output-dir ~/results

# Large file in the background, with a log
nohup python3 resolve_csv.py big.csv -y --no-children > resolve.log 2>&1 &
```

When started without a terminal (cron, pipes, `nohup`), the script behaves as if `-y` was given.

Exit codes: `0` success, `1` error, `2` no file name given, `130` cancelled.

---

## Settings

The **SETTINGS** block at the top of `resolve_csv.py` controls what is searched. Edit it in any text editor.

| Setting | Default | Purpose |
| --- | --- | --- |
| `INPUT_DIR` | `samples/` next to the script | Where input file names are looked up |
| `OUTPUT_DIR` | `output/` next to the script | Where results are written |
| `ONTOLOGIES` | phenotype: `efo, mondo, doid, hp`; drug: `chebi` | OLS4 ontologies searched per type (lowercase IDs) |
| `EXPAND_CHILDREN` | `{'efo': 1, 'mondo': 1, 'chebi': 1}` | Levels of child terms per ontology; `{}` switches off |
| `MAX_SEARCH_HITS` | 5 | Search hits kept per value (best match + related terms) |
| `MAX_CHILDREN` | 20 | Child terms fetched per term per level |
| `AUTO_KEYWORDS` | see above | Header words that mark drug and phenotype columns |
| `OXO_TARGETS` | MONDO, DOID, MeSH, UMLS | Targets used with `--oxo` |
| `REQUEST_TIMEOUT` | 15 s | Limit per request |
| `TERM_BUDGET` | 30 s | Limit per value |
| `MIN_INTERVAL` | 0.12 s | Gap between requests (about 8 per second) |
| `RETRIES` | 3 | Attempts on network errors, HTTP 429 and 5xx |
| `CACHE_FILE` | `~/.cache/resolve_csv/cache.json` | Where answers are cached |
| `CACHE_TTL` | 7 days | How long a cached answer is reused |

### Caching and speed

- **Caching:** successful answers are cached, so re-running a file, or a file with overlapping values, is much faster. Failed lookups aren't cached, so a re-run retries them. Delete the cache file or use `--no-cache` to force fresh answers.
- **Speed:** each new value needs one search, plus one request per matched ChEBI, EFO or MONDO term to fetch its children. In testing, 19 drugs took about 26 seconds. `--no-children` cuts each value to a single request.

---

## Troubleshooting

| Message or symptom | Fix |
| --- | --- |
| `File not found: …` | The message shows where it looked, suggests close names (`Did you mean: 1_drugs.csv?`) and lists the files in `samples/` |
| `… is a spreadsheet, not a CSV` | Open it in Excel, File → Save As → CSV UTF-8, and put the `.csv` in `samples/` |
| `… is a folder, not a file` | Give the name of a CSV file, not a folder |
| `doesn't look like a text CSV file` | The file has binary content; re-export it as CSV |
| `You don't have permission to read …` | Fix the file's permissions, e.g. `chmod u+r samples/file.csv` |
| `No CSV files in samples/ yet` | Copy your CSV into `samples/` (created automatically if missing), then run with its name |
| `isn't UTF-8 text` | In Excel: Save As → CSV UTF-8 |
| `No drug/phenotype columns detected` | Answer the per-column questions, or pass `-c "COL=drug"` |
| `Type 'gene' must be one of: drug, phenotype` | Genes aren't resolved; leave gene columns out of `-c`. They're copied unchanged. |
| `The input already has columns named …` | You're running on an already-resolved file; use the original |
| `Couldn't write the output … Is a file open in Excel?` | Close the file in Excel and run again |
| `SSL certificate check failed` (macOS) | Run `Install Certificates.command` from your Python folder in Applications |
| `network error reaching www.ebi.ac.uk` / `HTTP 503` | Check your connection, then re-run; matches already found come from the cache |
| Many `no_match` drugs | Use generic names; ChEBI has no DrugBank IDs |
| Many `fuzzy` matches | Check `best_match` for each; disease names vary more than drug names |
| Odd characters such as `â†’` (Windows) | Use Windows Terminal, or run `chcp 65001` first |

OxO is off by default because its long-term availability at EBI is uncertain. If `--oxo` reports errors, run without it.

---

## Sample files

`samples/` comes with four test inputs. Files 1 and 2 have a `note` column saying what each row should produce, which is copied into the output so you can compare.

| File | Tests |
| --- | --- |
| `1_drugs.csv` | Generic names, salt form, brand names, upper case, misspelling, DrugBank ID, blank |
| `2_phenotypes.csv` | Formal names, abbreviation, lay terms, MeSH wording, broad term, misspelling, blank |
| `3_clinic_export.tsv` | Tab-separated, headers `Rx`/`Dx` that need `-c`, multiple values per cell split on `\|` |
| `4_pgx_cohort.csv` | Drugs and phenotypes together, with an extra column passed through |

```bash
python3 resolve_csv.py 1_drugs.csv
python3 resolve_csv.py 3_clinic_export.tsv -y -c Rx=drug -c Dx=phenotype -s "|"
```

Your own CSVs go in the same folder; delete the samples once you no longer need them.