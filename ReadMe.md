# OLS CSV resolver

`resolve_csv.py` resolves terms live from the EBI OLS4 API using Python 3.8+ standard library only (plus `openpyxl` if you give it Excel files). Drug terms use ChEBI; phenotype terms use EFO, HP, and MONDO. Matching is attempted in this order: exact label, exact synonym, then fuzzy candidate matching. No result table is hardcoded.

## Layout and usage

```text
resolve_csv.py
README.md
samples/                 # optional bare-name input directory
output/                  # created automatically
```

Run without a column flag and the script detects which columns to resolve from their headers:

```bash
python3 resolve_csv.py patients.xlsx
```

A bare file name is looked up in `samples/`. A full path to a file anywhere also works.

## Which columns get resolved

The script looks at the header row and picks columns whose names contain certain keywords, for example `Phenotype`, `Disease`, `Ethnicity` or `Drug`. Drug columns are searched in ChEBI. Phenotype columns are searched in EFO, HP and MONDO.

- **A file with drugs only:** if only drug columns are found, only ChEBI is searched.
- **A file with a mix of drugs and phenotypes:** each column is sent to the right ontologies automatically. You don't need a separate flag.

The script prints the columns it detected before lookups start. Read that line to confirm it found the ones you expected.

## Choosing ontologies

To override which ontologies are searched for a type of column:

```bash
python3 resolve_csv.py patients.xlsx --ontology phenotype=hp,mondo,efo
```

Run `python3 resolve_csv.py --help` to see every option.

## Virtual environment setup (one time only)

This project uses a virtual environment so that `openpyxl` (needed for Excel files) is installed separately from your system Python. Create it once, then activate it each time you work. Because setup differs between operating systems, follow the official guides rather than a copy here:

- **Creating and activating a virtual environment** (Linux, macOS and Windows): https://packaging.python.org/en/latest/guides/installing-using-pip-and-virtual-environments/
- **Python tutorial, virtual environments and packages:** https://docs.python.org/3/tutorial/venv.html
- **`venv` module reference:** https://docs.python.org/3/library/venv.html
- **Installing from a requirements file with pip:** https://pip.pypa.io/en/stable/user_guide/#requirements-files
- **Download Python (3.8 or newer):** https://www.python.org/downloads/

Name the environment `.venv` and create it inside the `gen2phen-resolv` folder, so the activation commands in the next section work as written. Then, with the environment active, install the one dependency:

```bash
pip install openpyxl
```

If the project has a `requirements.txt`, run `pip install -r requirements.txt` instead.

## How to use it: step by step

Do the one-time setup first (see **Virtual environment setup** above). After that, follow these steps every time you resolve a file.

### Step 1: Open a terminal in the project folder

```bash
cd path/to/gen2phen-resolv
```

On Windows, you can also open the folder in File Explorer, click the address bar, type `cmd` and press Enter.

### Step 2: Activate the virtual environment

<details>
<summary><b>Linux / macOS</b></summary>

```bash
source .venv/bin/activate
```

</details>

<details>
<summary><b>Windows (Command Prompt)</b></summary>

```bat
.venv\Scripts\activate.bat
```

</details>

<details>
<summary><b>Windows (PowerShell)</b></summary>

```powershell
.venv\Scripts\Activate.ps1
```

</details>

You should now see `(.venv)` at the start of your prompt. If you don't, the script may fail with `No module named openpyxl` when you give it an Excel file.

### Step 3: Prepare your input file

1. Save your file as `.csv`, `.tsv`, `.txt` (delimited) or `.xlsx`.
2. Make sure the **column headers are in the first row**. Remove any title rows above them.
3. Check that the headers contain one of the keywords the script looks for (see **Which columns get resolved**), for example `Phenotype`, `Disease`, `Ethnicity` or `Drug`.
4. For Excel files, put the data on the **first sheet**. Other sheets are ignored.
5. Copy the file into the `samples/` folder. You can also leave it where it is and give the full path in Step 5.

### Step 4: Do a quick check run (recommended)

Start with exact matches only. This is faster and has no guesses that need checking:

```bash
python3 resolve_csv.py patients.xlsx --no-fuzzy
```

On Windows, use `python` instead of `python3` if `python3` isn't recognised.

Before the lookups start, the script prints which columns it detected and which ontologies it will search. **Read this line.** If a column is missing or wrongly detected, stop with `Ctrl+C`, rename the header and run again.

### Step 5: Run the full resolve

When the detected columns look right, run without `--no-fuzzy` to also get close matches for misspellings:

```bash
# Bare file name, looked up in samples/
python3 resolve_csv.py patients.xlsx

# Full path to a file anywhere
python3 resolve_csv.py "/home/me/data/patients.xlsx"
python3 resolve_csv.py "C:\Users\me\data\patients.xlsx"
```

Put quotes around paths that contain spaces.

Every term is looked up live online, so large files take a while. Leave the terminal open until the summary appears.

### Step 6: Read the summary in the terminal

When the run finishes, the script prints:

- how many terms were `matched`, `synonym`, `fuzzy` and `unmatched`
- a list of every **fuzzy** match (input term → chosen ontology term)
- a list of every **unmatched** term
- a warning if any requests failed

If you see a failed-request warning, check your internet connection and run Step 5 again. Those terms may be marked `unmatched` only because the lookup failed.

### Step 7: Find your output files

Two files are written to `output/`:

| file | what it is |
|---|---|
| `patients_<timestamp>_resolved.xlsx` | Your original file with the `_onto_code` and `_onto_term` columns filled in. It keeps the input's file type (`.xlsx` in, `.xlsx` out; `.csv` in, `.csv` out). |
| `patients_<timestamp>_terms.csv` | A review table with one row per unique term, its match, ontology ID, synonyms and status. |

Your original input file is never changed.

### Step 8: Review the results

1. Open the `_terms.csv` file in Excel or a text editor.
2. Filter the `status` column.
3. **Check every `fuzzy` row.** Make sure the chosen term really means what your input meant. For example, a misspelled drug can fuzzy-match a different drug.
4. **Look at every `unmatched` row.** Fix spelling in your input, try other ontologies (see **Choosing ontologies**) or map the term by hand.
5. `matched` and `synonym` rows are exact matches and normally need no checking.

### Step 9: Fix and re-run if needed

If you corrected terms in your input file, run it again. By default, rows that already have an ontology code or term are **left as they are**, so your manual fixes are kept. To replace existing values, add `--overwrite`:

```bash
python3 resolve_csv.py file_name.xlsx --overwrite
```

To try different ontologies for terms that didn't match:

```bash
python3 resolve_csv.py patients.xlsx --ontology phenotype=hp,mondo,efo
```

### Step 10: Deactivate the environment when you're done

```bash
deactivate
```

Next time, start again from Step 1. You don't need to repeat the one-time setup.

### Quick reference

<details>
<summary><b>Linux / macOS</b></summary>

```bash
cd path/to/gen2phen-resolv
source .venv/bin/activate
python3 resolve_csv.py patients.xlsx --no-fuzzy   # check run
python3 resolve_csv.py patients.xlsx              # full run
# review output/*_terms.csv, fix, re-run
deactivate
```

</details>

<details>
<summary><b>Windows</b></summary>

```bat
cd path\to\gen2phen-resolv
.venv\Scripts\activate.bat
python resolve_csv.py patients.xlsx --no-fuzzy
python resolve_csv.py patients.xlsx
deactivate
```

In PowerShell, use `.venv\Scripts\Activate.ps1` instead of the activate line.

</details>

To see every option the script accepts:

```bash
python3 resolve_csv.py --help
```