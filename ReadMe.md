## How to use it: step by step

Do the one-time setup first (see **Virtual environment setup** above). After that, follow these steps every time you resolve a file.

### Step 1: Open a terminal in the project folder

```bash
cd path/to/gen2phen-resolv
```

On Windows, you can also open the folder in File Explorer, click the address bar, type `cmd` and press Enter.

### Step 2: Activate the virtual environment

**Linux / macOS**

```bash
source .venv/bin/activate
```

**Windows (Command Prompt)**

```bat
.venv\Scripts\activate.bat
```

**Windows (PowerShell)**

```powershell
.venv\Scripts\Activate.ps1
```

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

```bash
cd path/to/gen2phen-resolv
source .venv/bin/activate                         # Windows: .venv\Scripts\activate
python3 resolve_csv.py patients.xlsx --no-fuzzy   # check run
python3 resolve_csv.py patients.xlsx              # full run
# review output/*_terms.csv, fix, re-run
deactivate
```

To see every option the script accepts:

```bash
python3 resolve_csv.py --help
```