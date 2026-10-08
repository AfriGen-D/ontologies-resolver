# resolve_csv.py

Looks up the **drugs** and **phenotypes** in your CSV file and tells you their standard names, IDs and synonyms.

## Folder structure

```text
gen2phen-resolv/
├── resolve_csv.py      the script
├── README.md           this file
├── samples/            put your CSV files here
│   ├── 1_drugs.csv
│   ├── 2_phenotypes.csv
│   ├── 3_clinic_export.tsv
│   └── 4_pgx_cohort.csv
└── output/             your results appear here (created automatically)
```

## You need

- Python 3.8 or newer (check with `python3 --version`)
- An internet connection

Nothing else to install.

## How to run it

1. Put your CSV file in the `samples/` folder.
2. Open a terminal in the `gen2phen-resolv` folder.
3. Run the script with your file name:

   ```bash
   python3 resolve_csv.py 1_drugs.csv
   ```

4. Press **Enter** at each question.

That's it. Your results are in the `output/` folder.

To skip the questions, add `-y`:

```bash
python3 resolve_csv.py 1_drugs.csv -y
```

## Example

```text
$ python3 resolve_csv.py 1_drugs.csv

Detected:
  drug_name  →  drug
Use these columns? (Y/n):                  ← press Enter

19 unique values to resolve (19 drugs).
Start? (Y/n):                              ← press Enter

  Type   Unique  Exact  Synonym  Fuzzy  No match
  drug       19     14        3      1         1

Check this fuzzy match:
  efavirenze  →  efavirenz [CHEBI:119486]
Not matched: DB00682

Wrote output/1_drugs_20261008_214312_resolved.csv
Wrote output/1_drugs_20261008_214312_drugs.csv
```

This means 18 of the 19 drugs were found. `efavirenze` was a typo, so check that the suggested `efavirenz` is right. `DB00682` wasn't found.

## Your CSV

- It needs a header row.
- Drug columns are found if the header contains **drug** or **medication**.
- Phenotype columns are found if the header contains **disease**, **phenotype**, **condition** or **trait**.
- Other columns are kept as they are.

If your columns have other names, the script asks you which is which.

## What you get

In `output/`, named after your file plus the date and time:

| File | What's in it |
| --- | --- |
| `..._drugs.csv` | One row per drug: what it matched, its ID, synonyms and related forms |
| `..._phenotypes.csv` | The same, for phenotypes |
| `..._resolved.csv` | Your original file with the results added |

Start with `_drugs.csv` or `_phenotypes.csv`.

## The `match` column

| Value | Meaning |
| --- | --- |
| `exact` | Found exactly |
| `synonym` | Found under another name (e.g. a brand name) |
| `fuzzy` | Closest match only: **please check it** |
| `no_match` | Not found: check the spelling |
| `empty` | The cell was blank |

## If something goes wrong

| Message | What to do |
| --- | --- |
| `File not found` | Check the file is in `samples/` and the name is spelled right |
| `is a spreadsheet, not a CSV` | In Excel: File → Save As → **CSV UTF-8** |
| `isn't UTF-8 text` | In Excel: File → Save As → **CSV UTF-8** |
| `network error` | Check your internet connection and run again |

For all options, run `python3 resolve_csv.py --help`.