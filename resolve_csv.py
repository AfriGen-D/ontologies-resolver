#!/usr/bin/env python3
"""
resolve_csv.py - resolve drug / phenotype / disease / ancestry terms in CSV, TSV
or Excel files against ontologies on EBI OLS4.

For each term column <Col>, these columns are filled (appended if missing):
    <Col>_onto_code, <Col>_onto_term, <Col>_onto_parent, <Col>_onto_category, <Col>_onto_xrefs

Usage:
    python3 resolve_csv.py samples/t1_fresh.csv
    python3 resolve_csv.py samples/t1_fresh.csv -y --no-fuzzy
    python3 resolve_csv.py patients.xlsx --overwrite

Install:
    pip install requests openpyxl
"""

import argparse
import csv
import difflib
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Missing package 'requests'. Install with: pip install requests openpyxl")

OLS = "https://www.ebi.ac.uk/ols4/api"
BASE_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = BASE_DIR / "samples"
OUTPUT_DIR = BASE_DIR / "output"

ONTOLOGIES = {
    "drug": ["chebi"],
    "phenotype": ["hp"],
    "disease": ["mondo", "doid"],
    "ancestry": ["afpo", "hancestro"],
}

HEADER_HINTS = {
    "drug": ["drug", "medication", "medicine", "compound", "treatment", "therapy"],
    "phenotype": ["phenotype", "symptom", "sign", "adverse", "side_effect", "side effect", "trait"],
    "disease": ["disease", "diagnosis", "condition", "disorder", "indication"],
    "ancestry": ["ancestry", "ethnicity", "ethnic", "race", "population"],
}

SUFFIXES = ["onto_code", "onto_term", "onto_parent", "onto_category", "onto_xrefs"]
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "gen2phen-resolv/1.0"
CACHE = {}


# ------------------------------------------------------------------ helpers
def norm(s):
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def cell_str(v):
    return "" if v is None else str(v).strip()


def fmt_time(sec):
    m, s = divmod(int(sec), 60)
    return f"{m}:{s:02d}"


def get_json(url, params=None, retries=3):
    key = (url, tuple(sorted((params or {}).items())))
    if key in CACHE:
        return CACHE[key]
    for attempt in range(retries):
        try:
            r = SESSION.get(url, params=params, timeout=30)
            if r.status_code == 200:
                CACHE[key] = r.json()
                return CACHE[key]
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
        except requests.RequestException:
            time.sleep(1.5 * (attempt + 1))
    return None


# ------------------------------------------------------------------ OLS lookups
def parent_labels(doc):
    out = []
    for p in (doc.get("hierarchicalParent") or doc.get("directParent") or [])[:3]:
        if isinstance(p, dict):
            out.append(p.get("label") or "")
        elif isinstance(p, str):
            out.append(p)
    return "; ".join(x for x in out if x)


def category_of(doc):
    anc = doc.get("hierarchicalAncestor") or doc.get("ancestor") or []
    labels = [a.get("label") if isinstance(a, dict) else a for a in anc]
    labels = [l for l in labels if l]
    return labels[-1] if labels else ""


def xrefs_of(doc):
    ann = doc.get("annotation") or {}
    refs = ann.get("database_cross_reference") or doc.get("database_cross_reference") or []
    if isinstance(refs, str):
        refs = [refs]
    return "; ".join(refs[:8])


def doc_to_hit(doc, status, score=""):
    return {
        "status": status,
        "id": doc.get("obo_id") or doc.get("short_form") or "",
        "label": doc.get("label") or "",
        "ontology": doc.get("ontology_name") or "",
        "score": score,
        "parent": parent_labels(doc),
        "category": category_of(doc),
        "xrefs": xrefs_of(doc),
        "definition": ((doc.get("description") or [""])[0] if doc.get("description") else ""),
        "obsolete": str(doc.get("is_obsolete", "")),
        "synonyms": "; ".join((doc.get("synonyms") or [])[:5]),
    }


def search(term, onts, exact=False, rows=10):
    params = {"q": term, "ontology": ",".join(onts), "rows": rows,
              "fieldList": "label,obo_id,short_form,ontology_name,description,synonyms,"
                           "is_obsolete,annotation,hierarchicalParent,hierarchicalAncestor"}
    if exact:
        params["exact"] = "true"
    data = get_json(f"{OLS}/search", params)
    return ((data or {}).get("response") or {}).get("docs") or []


def resolve_term(term, kind, fuzzy=True):
    onts = ONTOLOGIES[kind]
    t = norm(term)
    if not t:
        return {"status": "unmatched"}
    for o in onts:  # exact label, ontology priority order
        for d in search(term, [o], exact=True, rows=5):
            if norm(d.get("label")) == t:
                return doc_to_hit(d, "exact")
    for o in onts:  # synonym
        for d in search(term, [o], exact=True, rows=5):
            if t in [norm(s) for s in (d.get("synonyms") or [])]:
                return doc_to_hit(d, "synonym")
    if fuzzy:
        best, best_score = None, 0.0
        for d in search(term, onts, rows=10):
            sc = difflib.SequenceMatcher(None, t, norm(d.get("label"))).ratio()
            if sc > best_score:
                best, best_score = d, sc
        if best and best_score >= 0.85:
            return doc_to_hit(best, "fuzzy", f"{best_score:.2f}")
    return {"status": "unmatched"}


def resolve_code(code, kind):
    for o in ONTOLOGIES[kind]:
        for d in search(code, [o], exact=True, rows=3):
            if norm(d.get("obo_id")) == norm(code):
                return doc_to_hit(d, "mapped")
    return {"status": "unmatched"}


# ------------------------------------------------------------------ table I/O
def is_excel(p):
    return p.suffix.lower() in (".xlsx", ".xlsm")


def read_table(path):
    if is_excel(path):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit("Excel input needs openpyxl: pip install openpyxl")
        wb = load_workbook(path)
        ws = wb.active
        data = [[cell_str(c) for c in row] for row in ws.iter_rows(values_only=True)]
        if not data:
            sys.exit("Input file is empty.")
        header = [h.strip() for h in data[0]]
        rows = [r + [""] * (len(header) - len(r)) for r in data[1:]]
        return header, rows, {"sheet": ws.title}
    text = path.read_text(encoding="utf-8-sig")
    try:
        delim = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|").delimiter
    except csv.Error:
        delim = "\t" if path.suffix.lower() in (".tsv", ".tab") else ","
    data = list(csv.reader(text.splitlines(), delimiter=delim))
    if not data:
        sys.exit("Input file is empty.")
    header = [h.strip() for h in data[0]]
    rows = [r + [""] * (len(header) - len(r)) for r in data[1:]]
    return header, rows, {"delimiter": delim}


def write_table(input_path, out_path, header, rows, new_cols, orig_width, meta):
    if is_excel(input_path):
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        wb = load_workbook(input_path)
        ws = wb[meta["sheet"]]
        style_src = ws.cell(1, max(orig_width, 1))
        for c in sorted(new_cols):
            cell = ws.cell(1, c + 1, header[c])
            if style_src.has_style:
                cell._style = copy(style_src._style)
            ws.column_dimensions[get_column_letter(c + 1)].width = max(14, len(header[c]) + 2)
        for i, row in enumerate(rows):
            for c in range(len(header)):
                cell = ws.cell(i + 2, c + 1)
                if cell_str(cell.value) != row[c]:
                    cell.value = row[c] if row[c] != "" else None
        wb.save(out_path)
        return
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=meta["delimiter"])
        w.writerow(header)
        w.writerows(rows)


# ------------------------------------------------------------------ progress bar
class Progress:
    def __init__(self, total):
        self.total = max(total, 1)
        self.done = 0
        self.start = time.time()
        self.tty = sys.stderr.isatty()
        self.last = 0.0

    def step(self, current=""):
        self.done += 1
        now = time.time()
        elapsed = now - self.start
        eta = elapsed / self.done * (self.total - self.done)
        frac = self.done / self.total
        if self.tty:
            filled = int(30 * frac)
            bar = "█" * filled + "░" * (30 - filled)
            sys.stderr.write(f"\r  Resolving [{bar}] {self.done}/{self.total} {frac:4.0%}  "
                             f"{fmt_time(elapsed)} elapsed, ~{fmt_time(eta)} left  "
                             f"{str(current)[:28]:<28}")
            sys.stderr.flush()
        elif now - self.last >= 5 or self.done == self.total:
            self.last = now
            print(f"  Resolving {self.done}/{self.total} ({frac:.0%}), {fmt_time(elapsed)} elapsed")

    def finish(self):
        if self.tty:
            sys.stderr.write("\n")


# ------------------------------------------------------------------ main
def detect_columns(header):
    found = {}
    for i, h in enumerate(header):
        hl = norm(h)
        if any(hl.endswith("_" + s) or hl.endswith(" " + s) for s in SUFFIXES):
            continue
        for kind, hints in HEADER_HINTS.items():
            if any(hint in hl for hint in hints):
                found[i] = kind
                break
    return found


def ask(question):
    return input(f"{question} (Y/n): ").strip().lower() in ("", "y", "yes")


def main():
    ap = argparse.ArgumentParser(description="Resolve ontology terms in CSV/TSV/Excel files.")
    ap.add_argument("input", help="input file (path, or a file name inside samples/)")
    ap.add_argument("-y", "--yes", action="store_true", help="skip questions")
    ap.add_argument("--no-fuzzy", action="store_true", help="disable fuzzy matching")
    ap.add_argument("--overwrite", action="store_true", help="overwrite existing _onto_* values")
    ap.add_argument("--workers", type=int, default=6, help="parallel requests (default 6)")
    args = ap.parse_args()

    input_path = Path(args.input)
    if not input_path.exists() and (SAMPLES_DIR / args.input).exists():
        input_path = SAMPLES_DIR / args.input
    if not input_path.exists():
        sys.exit(f"File not found: {args.input}")

    print(f"Reading {input_path.name} ...")
    header, rows, meta = read_table(input_path)
    orig_width = len(header)

    cols = detect_columns(header)
    if not cols:
        sys.exit("No drug / phenotype / disease / ancestry columns detected from the headers.")
    print("Detected:")
    for i, kind in cols.items():
        print(f"  {header[i]:<20} -> {kind} ({', '.join(ONTOLOGIES[kind])})")
    if not args.yes and not ask("Use these columns?"):
        sys.exit("Cancelled.")

    # make sure the 5 output columns exist for each term column
    new_cols = set()
    out_idx = {}
    for i in cols:
        base = header[i]
        out_idx[i] = {}
        for suf in SUFFIXES:
            name = f"{base}_{suf}"
            if name in header:
                out_idx[i][suf] = header.index(name)
            else:
                header.append(name)
                for r in rows:
                    r.append("")
                out_idx[i][suf] = len(header) - 1
                new_cols.add(len(header) - 1)

    # collect unique terms
    jobs = set()
    for r in rows:
        for i, kind in cols.items():
            term = cell_str(r[i])
            if term and (args.overwrite or not cell_str(r[out_idx[i]["onto_code"]])):
                jobs.add((kind, term))
    jobs = sorted(jobs)
    if not jobs:
        print("Nothing to resolve (all rows already filled; use --overwrite to redo).")
        return
    print(f"\n{len(jobs)} unique term(s) to resolve.")
    if not args.yes and not ask("Start?"):
        sys.exit("Cancelled.")

    # resolve in parallel with a progress bar
    progress = Progress(len(jobs))
    results = {}

    def work(job):
        kind, term = job
        try:
            hit = resolve_term(term, kind, fuzzy=not args.no_fuzzy)
        except Exception as e:  # network problems etc.
            hit = {"status": "error", "note": str(e)}
        results[job] = hit
        progress.step(term)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        list(ex.map(work, jobs))
    progress.finish()

    # fill the table
    for r in rows:
        for i, kind in cols.items():
            hit = results.get((kind, cell_str(r[i])))
            if not hit or hit["status"] in ("unmatched", "error"):
                continue
            o = out_idx[i]
            r[o["onto_code"]] = hit["id"]
            r[o["onto_term"]] = hit["label"]
            r[o["onto_parent"]] = hit["parent"]
            r[o["onto_category"]] = hit["category"]
            r[o["onto_xrefs"]] = hit["xrefs"]

    # write outputs
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    resolved_path = OUTPUT_DIR / f"{input_path.stem}_{ts}_resolved{input_path.suffix}"
    terms_path = OUTPUT_DIR / f"{input_path.stem}_{ts}_terms.csv"
    write_table(input_path, resolved_path, header, rows, new_cols, orig_width, meta)

    review_cols = ["status", "id", "label", "ontology", "score", "parent", "category",
                   "xrefs", "definition", "obsolete", "synonyms", "note"]
    with open(terms_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "input_term"] + review_cols)
        for (kind, term), hit in sorted(results.items()):
            w.writerow([kind, term] + [hit.get(c, "") for c in review_cols])

    # summary
    statuses = ["exact", "synonym", "fuzzy", "unmatched", "error"]
    print(f"\n  {'Type':<10}{'Unique':>7}" + "".join(f"{s.capitalize():>11}" for s in statuses))
    for kind in sorted({k for k, _ in jobs}):
        hits = [h for (k, _), h in results.items() if k == kind]
        print(f"  {kind:<10}{len(hits):>7}" +
              "".join(f"{sum(h['status'] == s for h in hits):>11}" for s in statuses))
    fuzzy = [(t, h) for (_, t), h in results.items() if h["status"] == "fuzzy"]
    if fuzzy:
        print("\nCheck these fuzzy matches:")
        for t, h in sorted(fuzzy):
            print(f"  {t}  ->  {h['label']} [{h['id']}]  ({h['score']})")
    bad = sorted(t for (_, t), h in results.items() if h["status"] in ("unmatched", "error"))
    if bad:
        print("Not matched: " + ", ".join(bad))

    print(f"\nWrote {resolved_path}")
    print(f"Wrote {terms_path}")
    print("Added columns: " + (", ".join(header[c] for c in sorted(new_cols)) or "none"))


if __name__ == "__main__":
    main()