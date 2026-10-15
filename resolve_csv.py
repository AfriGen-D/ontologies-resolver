#!/usr/bin/env python3
"""
resolve_csv.py - resolve drug, phenotype and ancestry terms against EBI OLS4.

Drugs        -> ChEBI
Phenotypes   -> HPO
Diseases     -> MONDO (default), DOID, or both     (--disease)
Ancestry     -> AfPO (default), HANCESTRO, or both  (--ancestry)

When two ontologies are given, the first one listed has priority.

Matching order: exact label, exact synonym, fuzzy candidate.
Python 3.8+ standard library only (openpyxl needed for .xlsx).

Outputs (in output/ next to this script):
  <stem>_resolved_<YYYYMMDD_HHMMSS><input suffix>
  <stem>_terms_<YYYYMMDD_HHMMSS>.csv
"""

import argparse
import csv
import difflib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

OLS_SEARCH = "https://www.ebi.ac.uk/ols4/api/search"
BASE_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = BASE_DIR / "samples"
OUTPUT_DIR = BASE_DIR / "output"

# header word -> term type (whole-word match, case-insensitive)
COLUMN_KEYWORDS = {
    "drug": "drug", "drugs": "drug",
    "medication": "drug", "medications": "drug",
    "medicine": "drug", "medicines": "drug",
    "phenotype": "phenotype", "phenotypes": "phenotype",
    "disease": "disease", "diseases": "disease",
    "condition": "disease", "conditions": "disease",
    "diagnosis": "disease", "diagnoses": "disease",
    "ethnicity": "ancestry", "ancestry": "ancestry",
}

# a header containing any of these words is NOT a term column
# (e.g. "Drug dose", "drug_start_date", "Disease onset age")
COLUMN_EXCLUDE = {
    "dose", "dosage", "date", "age", "onset", "id", "code", "start", "stop",
    "end", "duration", "route", "frequency", "freq", "unit", "units", "count",
    "number", "num", "status", "year", "years", "time", "storage", "notes",
    "comment", "comments",
}

# Ontologies each type may use (OLS ontology IDs). Add new options here.
ALLOWED_ONTOLOGIES = {
    "drug": ["chebi"],
    "phenotype": ["hp"],
    "disease": ["mondo", "doid"],
    "ancestry": ["afpo", "hancestro"],
}

# Used when the matching terminal option is not given.
# Order = priority when several ontologies return a match.
DEFAULT_ONTOLOGIES = {
    "drug": ["chebi"],
    "phenotype": ["hp"],
    "disease": ["mondo"],
    "ancestry": ["afpo"],
}

# friendly names accepted on the terminal -> OLS ontology ID
ONTOLOGY_ALIASES = {
    "hpo": "hp",
    "ancestral": "hancestro",
}

SUPPORTED_SUFFIXES = (".csv", ".tsv", ".txt", ".xlsx")
FUZZY_CUTOFF = 0.8
REQUEST_PAUSE = 0.1
OUTPUT_SUFFIXES = ("_onto_code", "_onto_term")
HIT_STATUSES = ("mapped", "matched", "synonym", "fuzzy", "split")

# Combined terms ("Breast & Ovarian Cancer") are split on these when the
# whole term has no exact match. Codes and labels are joined with
# MULTI_SEPARATOR in the output cells.
SPLIT_PATTERN = r"\s*(?:&|\+|;|/|\band\b)\s*"
MULTI_SEPARATOR = "; "
DEFAULT_MAPPING_FILE = BASE_DIR / "mappings.csv"

# Cell values that mean "no data". These are skipped, never sent to OLS,
# and their _onto_code / _onto_term cells are left empty.
MISSING_VALUES = {
    "na", "n/a", "n.a.", "nan", "none", "null", "nil", "-", "--", "?",
    "unknown", "not known", "not reported", "not available", "not applicable",
    "not specified", "unspecified", "nr", "nd", "not done", "missing",
}


class OLSError(Exception):
    """OLS could not be reached after retries."""


# ----------------------------------------------------------------- paths
def resolve_input_path(name):
    p = Path(name).expanduser()
    if p.is_file():
        return p
    candidate = SAMPLES_DIR / name
    if candidate.is_file():
        return candidate
    sys.exit(f"Input file not found: {name} (also looked in {SAMPLES_DIR})")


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


def cell_text(value):
    return "" if value is None else str(value).strip()


def load_openpyxl():
    try:
        import openpyxl
    except ImportError:
        sys.exit("Excel files need openpyxl: pip install openpyxl")
    return openpyxl


def read_table(path):
    """Return (header, rows).

    CSV/TSV: every cell is a string.
    XLSX: cells keep their native types (numbers, dates) so they are written
    back unchanged; term cells are converted to text only for lookup.
    """
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        sys.exit(f"Unsupported file type '{path.suffix}'. Use: {', '.join(SUPPORTED_SUFFIXES)}")
    if suffix == ".xlsx":
        openpyxl = load_openpyxl()
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        data = [list(row) for row in ws.iter_rows(values_only=True)]
        wb.close()
        # drop fully empty trailing rows that Excel often leaves behind
        while data and all(c is None or cell_text(c) == "" for c in data[-1]):
            data.pop()
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            data = list(csv.reader(fh, delimiter=delimiter_for(path)))
    if not data:
        sys.exit("Input file is empty.")
    header = [cell_text(h) for h in data[0]]
    rows = data[1:]
    width = len(header)
    blank = None if suffix == ".xlsx" else ""
    rows = [list(r) + [blank] * (width - len(r)) for r in rows]
    return header, rows


def write_table(src_path, dst_path, header, rows):
    suffix = dst_path.suffix.lower()
    if suffix == ".xlsx":
        openpyxl = load_openpyxl()
        # edit a copy of the original workbook so other sheets, formatting
        # and formulas outside the term columns are preserved
        wb = openpyxl.load_workbook(src_path)
        ws = wb.active
        for c, value in enumerate(header, start=1):
            ws.cell(row=1, column=c, value=value)
        for r_i, row in enumerate(rows, start=2):
            for c, value in enumerate(row, start=1):
                cell = ws.cell(row=r_i, column=c)
                if cell.value != value and not (cell.value is None and value in ("", None)):
                    cell.value = value
        wb.save(dst_path)
    else:
        with open(dst_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter=delimiter_for(dst_path))
            w.writerow(header)
            w.writerows(rows)


# --------------------------------------------------------------- columns
def header_words(name):
    """Split a header into lowercase words: 'drugStartDate' -> drug, start, date."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return re.findall(r"[a-z]+", spaced.lower())


def detect_columns(header):
    """Return {column index: term type} based on whole-word header keywords."""
    found = {}
    for i, name in enumerate(header):
        if name.strip().lower().endswith(OUTPUT_SUFFIXES):
            continue
        words = header_words(name)
        if any(w in COLUMN_EXCLUDE for w in words):
            continue
        for w in words:
            if w in COLUMN_KEYWORDS:
                found[i] = COLUMN_KEYWORDS[w]
                break
    return found


def columns_from_args(header, items, types):
    """--column NAME=TYPE overrides automatic detection."""
    lookup = {h.strip().lower(): i for i, h in enumerate(header)}
    found = {}
    for item in items:
        if "=" not in item:
            sys.exit(f"--column expects NAME=TYPE (got '{item}')")
        name, kind = item.rsplit("=", 1)
        name, kind = name.strip(), kind.strip().lower()
        if kind not in types:
            sys.exit(f"Unknown type '{kind}'. Use: {', '.join(types)}")
        if name.lower() not in lookup:
            sys.exit(f"Column '{name}' not found. Header is: {', '.join(header)}")
        found[lookup[name.lower()]] = kind
    return found


def find_header(header, name):
    """Index of a header (case- and surrounding-space-insensitive), or None."""
    target = name.strip().lower()
    for i, h in enumerate(header):
        if h.strip().lower() == target:
            return i
    return None


def output_prefix(header, name):
    """Pick where results go for a term column.

    Uses an existing <prefix>_onto_code / <prefix>_onto_term pair if the file
    already has one, trying the full column name first and then shorter
    underscore-separated prefixes ('Phenotype_Main' -> 'Phenotype').
    Otherwise the full column name is used and new columns are added.
    """
    name = name.strip()
    parts = name.split("_")
    for n in range(len(parts), 0, -1):
        prefix = "_".join(parts[:n])
        if (find_header(header, prefix + "_onto_code") is not None
                and find_header(header, prefix + "_onto_term") is not None):
            return prefix
    return name


def parse_into(header, items):
    """--into NAME=PREFIX -> {column index: prefix}"""
    out = {}
    for item in items or []:
        if "=" not in item:
            sys.exit(f"--into expects NAME=PREFIX (got '{item}')")
        name, prefix = (s.strip() for s in item.rsplit("=", 1))
        i = find_header(header, name)
        if i is None:
            sys.exit(f"--into: column '{name}' not found.")
        if not prefix:
            sys.exit(f"--into {name}= needs a prefix")
        out[i] = prefix
    return out


# ------------------------------------------------------------------- OLS
def ols_search(query, ontologies, exact=False, rows=15):
    params = {
        "q": query,
        "ontology": ",".join(ontologies),
        "rows": rows,
        "local": "true",  # only terms defined by the ontology, not imports
        "fieldList": "iri,obo_id,label,synonym,ontology_name",
    }
    if exact:
        params["exact"] = "true"
    url = OLS_SEARCH + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    last_error = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp).get("response", {}).get("docs", [])
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = exc
            time.sleep(1 + attempt)
    raise OLSError(f"OLS request failed for '{query}': {last_error}")


def norm(text):
    return " ".join((text or "").lower().split())


def as_list(value):
    if not value:
        return []
    return value if isinstance(value, list) else [value]


def doc_to_hit(doc, status, score=None):
    return {
        "status": status,
        "id": doc.get("obo_id") or doc.get("iri", ""),
        "label": doc.get("label", "") or "",
        "synonyms": "; ".join(as_list(doc.get("synonym"))),
        "ontology": doc.get("ontology_name", "") or "",
        "score": "" if score is None else f"{score:.2f}",
    }


def empty_hit(status, note=""):
    return {"status": status, "id": "", "label": "", "synonyms": "",
            "ontology": "", "score": "", "note": note}


def exact_in_docs(target, docs):
    """Exact label first, then exact synonym, within one result list."""
    for d in docs:
        if norm(d.get("label")) == target:
            return doc_to_hit(d, "matched", 1.0)
    for d in docs:
        if target in [norm(s) for s in as_list(d.get("synonym"))]:
            return doc_to_hit(d, "synonym", 1.0)
    return None


def exact_lookup(term, ontologies):
    """Exact label / synonym, one ontology at a time so the order given on
    the terminal is the priority order. Returns a hit or None."""
    target = norm(term)
    for ont in ontologies:
        hit = exact_in_docs(target, ols_search(term.strip(), [ont], exact=True))
        if hit:
            return hit
        time.sleep(REQUEST_PAUSE)
    return None


def fuzzy_lookup(term, ontologies):
    """Closest candidate across all ontologies. Returns a hit or None."""
    target = norm(term)
    docs = ols_search(term.strip(), ontologies, exact=False)
    # OLS exact search can miss on case/spacing; catch that here
    hit = exact_in_docs(target, docs)
    if hit:
        return hit
    rank = {o: n for n, o in enumerate(ontologies)}
    best, best_key = None, None
    for d in docs:
        names = [d.get("label") or ""] + as_list(d.get("synonym"))
        score = max(difflib.SequenceMatcher(None, target, norm(n)).ratio() for n in names)
        # higher score wins; ties go to the higher-priority ontology
        key = (score, -rank.get(d.get("ontology_name", ""), len(rank)))
        if best_key is None or key > best_key:
            best, best_key = d, key
    if best is not None and best_key[0] >= FUZZY_CUTOFF:
        return doc_to_hit(best, "fuzzy", best_key[0])
    return None


def split_term(term):
    """'Breast & Ovarian Cancer' -> ['Breast Cancer', 'Ovarian Cancer'].

    Splits on SPLIT_PATTERN. When an earlier part is a single word and the
    last part has several, the last part's trailing words are shared:
    'Breast' + 'Ovarian Cancer' -> 'Breast Cancer'.
    """
    parts = [p.strip() for p in re.split(SPLIT_PATTERN, term, flags=re.IGNORECASE) if p.strip()]
    if len(parts) < 2:
        return parts
    last_words = parts[-1].split()
    if len(last_words) >= 2:
        tail = " ".join(last_words[1:])
        parts = [p + " " + tail if len(p.split()) == 1 else p for p in parts[:-1]] + [parts[-1]]
    # drop duplicates, keep order
    seen, out = set(), []
    for p in parts:
        if norm(p) not in seen:
            seen.add(norm(p))
            out.append(p)
    return out


def resolve_parts(parts, ontologies, fuzzy):
    hits, failed = [], []
    for part in parts:
        hit = exact_lookup(part, ontologies)
        if hit is None and fuzzy:
            hit = fuzzy_lookup(part, ontologies)
        if hit is None:
            failed.append(part)
        else:
            hits.append(hit)
    note = "split into: " + " | ".join(parts)
    if failed:
        # don't write a partial answer; leave it for manual mapping
        return empty_hit("unmatched", note + "; no match for: " + " | ".join(failed))
    scores = [float(h["score"]) for h in hits if h["score"]]
    ontologies_used = []
    for h in hits:
        if h["ontology"] not in ontologies_used:
            ontologies_used.append(h["ontology"])
    return {
        "status": "split",
        "id": MULTI_SEPARATOR.join(h["id"] for h in hits),
        "label": MULTI_SEPARATOR.join(h["label"] for h in hits),
        "synonyms": "",
        "ontology": MULTI_SEPARATOR.join(ontologies_used),
        "score": f"{min(scores):.2f}" if scores else "",
        "note": note + " (" + ", ".join(f"{p} -> {h['status']}" for p, h in zip(parts, hits)) + ")",
    }


def resolve_term(term, ontologies, fuzzy=True, split=True):
    if not norm(term):
        return empty_hit("empty")
    try:
        # 1+2. exact label / synonym on the whole term
        hit = exact_lookup(term, ontologies)
        if hit:
            return hit
        # 3. combined term ("A & B Cancer"): resolve each part
        if split:
            parts = split_term(term)
            if len(parts) > 1:
                return resolve_parts(parts, ontologies, fuzzy)
        # 4. fuzzy candidate on the whole term
        if fuzzy:
            hit = fuzzy_lookup(term, ontologies)
            if hit:
                return hit
    except OLSError as exc:
        return empty_hit("error", str(exc))
    return empty_hit("unmatched")


# -------------------------------------------------------------- mappings
def load_mappings(path):
    """Read a mapping CSV: type, input_term, id, label (extra columns ignored).

    The _terms_ review file has these columns, so rows can be copied straight
    from it. Leave 'type' empty (or '*') to apply to every column type.
    Returns {(type, normalised term): (id, label)}.
    """
    mappings = {}
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        fields = {(f or "").strip().lower(): f for f in (reader.fieldnames or [])}
        for need in ("input_term", "id"):
            if need not in fields:
                sys.exit(f"Mapping file {path} needs columns: type, input_term, id, label")
        for row in reader:
            get = lambda k: (row.get(fields.get(k, ""), "") or "").strip()
            term, code = get("input_term"), get("id")
            if not term or not code:
                continue
            kind = get("type").lower() or "*"
            mappings[(kind, norm(term))] = (code, get("label"))
    return mappings


def mapped_hit(mappings, kind, term):
    found = mappings.get((kind, norm(term))) or mappings.get(("*", norm(term)))
    if not found:
        return None
    code, label = found
    return {"status": "mapped", "id": code, "label": label, "synonyms": "",
            "ontology": "mapping file", "score": "", "note": ""}


# ------------------------------------------------------------------ main
def parse_ontology_choice(kind, value):
    """'mondo,doid' -> ['mondo', 'doid'], checked against ALLOWED_ONTOLOGIES."""
    if value is None:
        return list(DEFAULT_ONTOLOGIES[kind])
    allowed = ALLOWED_ONTOLOGIES[kind]
    chosen = []
    for raw in value.split(","):
        ont = raw.strip().lower()
        if not ont:
            continue
        ont = ONTOLOGY_ALIASES.get(ont, ont)
        if ont not in allowed:
            sys.exit(f"--{kind}: '{raw.strip()}' is not allowed. Choose from: {', '.join(allowed)}")
        if ont not in chosen:
            chosen.append(ont)
    if not chosen:
        sys.exit(f"--{kind} needs at least one of: {', '.join(allowed)}")
    return chosen


def ontology_help(kind):
    allowed = ALLOWED_ONTOLOGIES[kind]
    default = ",".join(DEFAULT_ONTOLOGIES[kind])
    if len(allowed) == 1:
        return f"ontology for {kind} columns (only option: {allowed[0]})"
    return (f"ontologies for {kind} columns: one of {', '.join(allowed)}, or two separated "
            f"by a comma (first one has priority). Default: {default}")


def main():
    ap = argparse.ArgumentParser(description="Resolve drug/phenotype/disease/ancestry terms via EBI OLS4.")
    ap.add_argument("input", help="file name (looked up in samples/) or a path")
    ap.add_argument("--no-fuzzy", action="store_true", help="exact label/synonym matching only")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace existing _onto_code/_onto_term values (cleared if no match)")
    for kind in ALLOWED_ONTOLOGIES:
        ap.add_argument(f"--{kind}", metavar="ONT[,ONT]", help=ontology_help(kind))
    ap.add_argument("--column", action="append", metavar="NAME=TYPE",
                    help="use this column as TYPE (drug, phenotype, disease, ancestry) "
                         "instead of auto-detection, e.g. 'Dx=disease' (repeatable)")
    ap.add_argument("--map", metavar="FILE",
                    help="mapping CSV (type,input_term,id,label) applied before OLS. "
                         f"Default: {DEFAULT_MAPPING_FILE.name} next to this script, if it exists")
    ap.add_argument("--no-map", action="store_true", help="ignore the mapping file")
    ap.add_argument("--no-split", action="store_true",
                    help="don't split combined terms like 'Breast & Ovarian Cancer'")
    ap.add_argument("--into", action="append", metavar="NAME=PREFIX",
                    help="write results for column NAME into PREFIX_onto_code / PREFIX_onto_term, "
                         "e.g. 'Phenotype=Clinical' (repeatable)")
    args = ap.parse_args()

    input_path = resolve_input_path(args.input)
    ontologies = {kind: parse_ontology_choice(kind, getattr(args, kind)) for kind in ALLOWED_ONTOLOGIES}
    header, rows = read_table(input_path)
    is_xlsx = input_path.suffix.lower() == ".xlsx"

    if args.column:
        columns = columns_from_args(header, args.column, ontologies)
    else:
        columns = detect_columns(header)
    if not columns:
        sys.exit("No drug/phenotype/disease/ancestry columns detected from the header names. "
                 "Rename the headers or use --column NAME=TYPE.")
    mappings = {}
    if not args.no_map:
        map_path = Path(args.map).expanduser() if args.map else DEFAULT_MAPPING_FILE
        if args.map and not map_path.is_file():
            sys.exit(f"Mapping file not found: {map_path}")
        if map_path.is_file():
            mappings = load_mappings(map_path)
            print(f"Mapping file: {map_path} ({len(mappings)} entries)")

    explicit_prefixes = parse_into(header, args.into)
    prefixes = {}
    for i in sorted(columns):
        prefixes[i] = explicit_prefixes.get(i) or output_prefix(header, header[i])
    used = {}
    for i, p in prefixes.items():
        if p.lower() in used:
            sys.exit(f"Columns '{header[used[p.lower()]]}' and '{header[i]}' would both write to "
                     f"{p}_onto_code / {p}_onto_term. Use --into to separate them.")
        used[p.lower()] = i

    print("Detected columns:")
    for i, kind in sorted(columns.items()):
        print(f"  [{kind}] {header[i]} -> {', '.join(ontologies[kind]).upper()}"
              f"  => {prefixes[i]}_onto_code / {prefixes[i]}_onto_term")

    # add output columns (or reuse them if they already exist)
    new_header = list(header)
    code_idx, term_idx = {}, {}
    for i in sorted(columns):
        name = prefixes[i]
        for suffix, store in (("_onto_code", code_idx), ("_onto_term", term_idx)):
            col = find_header(new_header, name + suffix)
            if col is not None:
                store[i] = col
            else:
                new_header.append(name + suffix)
                store[i] = len(new_header) - 1
    width = len(new_header)
    blank = None if is_xlsx else ""
    out_rows = [r + [blank] * (width - len(r)) for r in rows]

    cache = {}   # (kind, normalised term) -> hit
    review = {}  # (kind, normalised term) -> (first spelling seen, hit)
    missing = {}  # column name -> number of NA-style cells skipped
    for r in out_rows:
        for i, kind in columns.items():
            term = cell_text(r[i])
            if not term:
                continue
            if norm(term) in MISSING_VALUES:
                missing[header[i]] = missing.get(header[i], 0) + 1
                continue
            has_values = cell_text(r[code_idx[i]]) and cell_text(r[term_idx[i]])
            if has_values and not args.overwrite:
                continue  # keep manual / existing values
            key = (kind, norm(term))
            if key not in cache:
                hit = mapped_hit(mappings, kind, term)
                if hit is None:
                    print(f"  resolving ({kind}): {term}")
                    hit = resolve_term(term, ontologies[kind], fuzzy=not args.no_fuzzy,
                                       split=not args.no_split)
                cache[key] = hit
                review[key] = (term, cache[key])
                time.sleep(REQUEST_PAUSE)
            hit = cache[key]
            if hit["status"] in HIT_STATUSES:
                r[code_idx[i]] = hit["id"]
                r[term_idx[i]] = hit["label"]
            elif hit["status"] == "unmatched":
                # with --overwrite, don't leave a stale code from an earlier run
                r[code_idx[i]] = blank
                r[term_idx[i]] = blank
            # "error": leave existing values untouched

    resolved_path, terms_path = build_output_paths(input_path)
    write_table(input_path, resolved_path, new_header, out_rows)

    with open(terms_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "input_term", "status", "score", "ontology", "id", "label", "synonyms", "note"])
        for key in sorted(review):
            term, h = review[key]
            w.writerow([key[0], term, h["status"], h.get("score", ""), h["ontology"],
                        h["id"], h["label"], h["synonyms"], h.get("note", "")])

    counts = {}
    for _, h in review.values():
        counts[h["status"]] = counts.get(h["status"], 0) + 1
    print("\nSummary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing to resolve")
    for col, n in missing.items():
        print(f"Skipped {n} empty/NA cell(s) in {col}")
    if counts.get("error"):
        print(f"WARNING: {counts['error']} term(s) could not be looked up (network/OLS error). "
              "Re-run later; their cells were left unchanged.")
    print(f"Resolved file: {resolved_path}")
    print(f"Review table:  {terms_path}")


if __name__ == "__main__":
    main()