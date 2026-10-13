#!/usr/bin/env python3
"""
resolve_csv.py - resolve drug and phenotype terms against EBI OLS4.

Drugs        -> ChEBI
Phenotypes   -> EFO, HP, MONDO

Matching order: exact label, exact synonym, fuzzy candidate.
Python 3.8+ standard library only (openpyxl needed for .xlsx).

Outputs (in output/):
  <stem>_resolved_<YYYYMMDD_HHMMSS><input suffix>
  <stem>_terms_<YYYYMMDD_HHMMSS>.csv
"""

import argparse
import csv
import difflib
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

OLS_SEARCH = "https://www.ebi.ac.uk/ols4/api/search"
SAMPLES_DIR = Path("samples")
OUTPUT_DIR = Path("output")

# header keyword -> term type
COLUMN_KEYWORDS = {
    "drug": "drug",
    "medication": "drug",
    "phenotype": "phenotype",
    "disease": "phenotype",
    "condition": "phenotype",
    "ethnicity": "phenotype",
}

DEFAULT_ONTOLOGIES = {
    "drug": ["chebi"],
    "phenotype": ["efo", "hp", "mondo"],
}

FUZZY_CUTOFF = 0.8
REQUEST_PAUSE = 0.1


# ----------------------------------------------------------------- paths
def resolve_input_path(name):
    p = Path(name)
    if p.exists():
        return p
    candidate = SAMPLES_DIR / name
    if candidate.exists():
        return candidate
    sys.exit(f"Input file not found: {name} (also looked in {SAMPLES_DIR}/)")


def build_output_paths(input_path, output_dir=OUTPUT_DIR):
    """<stem>_resolved_<stamp><suffix> and <stem>_terms_<stamp>.csv"""
    input_path = Path(input_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    resolved = output_dir / f"{input_path.stem}_resolved_{stamp}{input_path.suffix}"
    terms = output_dir / f"{input_path.stem}_terms_{stamp}.csv"
    return resolved, terms


# ------------------------------------------------------------------- I/O
def delimiter_for(path):
    return "\t" if path.suffix.lower() in (".tsv", ".txt") else ","


def read_table(path):
    """Return (header, rows) where rows is a list of lists of strings."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            sys.exit("Excel files need openpyxl: pip install openpyxl")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        data = [["" if c is None else str(c) for c in row] for row in ws.iter_rows(values_only=True)]
        wb.close()
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            data = list(csv.reader(fh, delimiter=delimiter_for(path)))
    if not data:
        sys.exit("Input file is empty.")
    header, rows = data[0], data[1:]
    width = len(header)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return header, rows


def write_table(path, header, rows):
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(header)
        for r in rows:
            ws.append(r)
        wb.save(path)
    else:
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter=delimiter_for(path))
            w.writerow(header)
            w.writerows(rows)


# --------------------------------------------------------------- columns
def detect_columns(header):
    """Return {column index: term type} based on header keywords."""
    found = {}
    for i, name in enumerate(header):
        low = name.strip().lower()
        for kw, kind in COLUMN_KEYWORDS.items():
            if kw in low and not low.endswith(("_onto_code", "_onto_term")):
                found[i] = kind
                break
    return found


# ------------------------------------------------------------------- OLS
def ols_search(query, ontologies, exact=False, rows=15):
    params = {
        "q": query,
        "ontology": ",".join(ontologies),
        "rows": rows,
        "fieldList": "iri,obo_id,label,synonym,ontology_name",
    }
    if exact:
        params["exact"] = "true"
    url = OLS_SEARCH + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp).get("response", {}).get("docs", [])
        except Exception:
            if attempt == 2:
                return []
            time.sleep(1 + attempt)
    return []


def doc_to_hit(doc, status):
    return {
        "status": status,
        "id": doc.get("obo_id") or doc.get("iri", ""),
        "label": doc.get("label", ""),
        "synonyms": "; ".join(doc.get("synonym", []) or []),
        "ontology": doc.get("ontology_name", ""),
    }


def resolve_term(term, ontologies, fuzzy=True):
    q = term.strip()
    if not q:
        return {"status": "empty", "id": "", "label": "", "synonyms": "", "ontology": ""}
    low = q.lower()

    # 1. exact label
    docs = ols_search(q, ontologies, exact=True)
    for d in docs:
        if (d.get("label") or "").lower() == low:
            return doc_to_hit(d, "matched")

    # 2. exact synonym
    for d in docs:
        if low in [s.lower() for s in (d.get("synonym") or [])]:
            return doc_to_hit(d, "synonym")
    time.sleep(REQUEST_PAUSE)

    # 3. fuzzy candidate
    if fuzzy:
        docs = ols_search(q, ontologies, exact=False)
        best, best_score = None, 0.0
        for d in docs:
            names = [d.get("label") or ""] + list(d.get("synonym") or [])
            for n in names:
                score = difflib.SequenceMatcher(None, low, n.lower()).ratio()
                if score > best_score:
                    best, best_score = d, score
        if best is not None and best_score >= FUZZY_CUTOFF:
            return doc_to_hit(best, "fuzzy")

    return {"status": "unmatched", "id": "", "label": "", "synonyms": "", "ontology": ""}


# ------------------------------------------------------------------ main
def parse_ontology_overrides(items):
    out = dict(DEFAULT_ONTOLOGIES)
    for item in items or []:
        if "=" not in item:
            sys.exit(f"--ontology expects type=ont1,ont2 (got '{item}')")
        kind, onts = item.split("=", 1)
        kind = kind.strip().lower()
        if kind not in out:
            sys.exit(f"Unknown type '{kind}'. Use: {', '.join(out)}")
        out[kind] = [o.strip().lower() for o in onts.split(",") if o.strip()]
    return out


def main():
    ap = argparse.ArgumentParser(description="Resolve drug/phenotype terms via EBI OLS4.")
    ap.add_argument("input", help="file name (looked up in samples/) or a path")
    ap.add_argument("--no-fuzzy", action="store_true", help="exact label/synonym matching only")
    ap.add_argument("--overwrite", action="store_true", help="replace existing _onto_code/_onto_term values")
    ap.add_argument("--ontology", action="append", metavar="TYPE=ONT,ONT",
                    help="override ontologies, e.g. phenotype=hp,mondo,efo (repeatable)")
    args = ap.parse_args()

    input_path = resolve_input_path(args.input)
    ontologies = parse_ontology_overrides(args.ontology)
    header, rows = read_table(input_path)

    columns = detect_columns(header)
    if not columns:
        sys.exit("No drug/phenotype columns detected from the header names.")
    print("Detected columns:")
    for i, kind in columns.items():
        print(f"  [{kind}] {header[i]} -> {', '.join(ontologies[kind]).upper()}")

    # add output columns next to each detected column
    new_header = list(header)
    code_idx, term_idx = {}, {}
    for i in sorted(columns):
        name = header[i]
        for suffix, store in (("_onto_code", code_idx), ("_onto_term", term_idx)):
            col = name + suffix
            if col in new_header:
                store[i] = new_header.index(col)
            else:
                new_header.append(col)
                store[i] = len(new_header) - 1
    width = len(new_header)
    out_rows = [r + [""] * (width - len(r)) for r in rows]

    cache = {}
    review = {}  # (kind, term) -> hit
    for r in out_rows:
        for i, kind in columns.items():
            term = r[i].strip()
            if not term:
                continue
            if r[code_idx[i]] and r[term_idx[i]] and not args.overwrite:
                continue  # keep manual / existing values
            key = (kind, term.lower())
            if key not in cache:
                print(f"  resolving ({kind}): {term}")
                cache[key] = resolve_term(term, ontologies[kind], fuzzy=not args.no_fuzzy)
                review[(kind, term)] = cache[key]
                time.sleep(REQUEST_PAUSE)
            hit = cache[key]
            if hit["status"] in ("matched", "synonym", "fuzzy"):
                r[code_idx[i]] = hit["id"]
                r[term_idx[i]] = hit["label"]

    resolved_path, terms_path = build_output_paths(input_path)
    write_table(resolved_path, new_header, out_rows)

    with open(terms_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "input_term", "status", "ontology", "id", "label", "synonyms"])
        for (kind, term), h in sorted(review.items()):
            w.writerow([kind, term, h["status"], h["ontology"], h["id"], h["label"], h["synonyms"]])

    counts = {}
    for h in review.values():
        counts[h["status"]] = counts.get(h["status"], 0) + 1
    print("\nSummary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing to resolve")
    print(f"Resolved file: {resolved_path}")
    print(f"Review table:  {terms_path}")


if __name__ == "__main__":
    main()