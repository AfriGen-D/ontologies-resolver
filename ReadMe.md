# OLS CSV resolver

`resolve_csv.py` resolves terms live from the EBI OLS4 API using Python 3.8+ standard library only. Drug terms use ChEBI; phenotype terms use EFO, HP, and MONDO. Matching is attempted in this order: exact label, exact synonym, then fuzzy candidate matching. No result table is hardcoded.

## Layout and usage

```text
resolve_csv.py
README.md
samples/                 # optional bare-name input directory
output/                  # created automatically
```

Run without a column flag:

```bash
python3 resolve_csv.py samples/1_drugs.csv
# or, when 1_drugs.csv is in samples/:
python3 resolve_csv.py 1_drugs.csv
```

The input may be a CSV or TSV and its delimiter is detected. Columns are selected from their headers: names containing `drug` or `medication` are resolved as drugs; names containing `disease`, `phenotype`, `condition`, or `trait` are resolved as phenotypes. If no header matches, the first column is used as a drug column and the choice is printed. Multiple matching columns are all included in the output.

`--workers 6` changes concurrency, and `--output path.csv` overrides the default destination. The old `--column`/`-c` option is accepted, ignored, and noted for compatibility; it is not needed.

Without `--output`, output is always created under `output/` beside the script as `<inputstem>_YYYYMMDD_HHMMSS_resolved.csv`.

## Output columns

`child_term`, `canonical_match`, `ontology_id`, `category`, `synonyms`, `status`.

Synonyms are cleaned (whitespace, tabs, and newlines normalized), deduplicated, exclude the canonical name, and joined with ` | `. CSV quoting is handled by Python's `csv` module.

## Status values

| status | meaning |
|---|---|
| `matched` | input exactly matches the ontology label |
| `synonym` | input exactly matches an ontology synonym |
| `fuzzy` | best returned candidate passes the fuzzy threshold |
| `unmatched` | no acceptable OLS result, or the request failed |

The resolver uses short HTTP timeouts, retries transient requests, runs requests in parallel, and prints progress to stderr.
