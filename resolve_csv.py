#!/usr/bin/env python3
"""Resolve terms in delimited text files or Excel workbooks via EBI OLS4."""
import argparse, csv, difflib, json, re, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

OLS = "https://www.ebi.ac.uk/ols4/api"
BASE = Path(__file__).resolve().parent
SAMPLES, OUTPUT = BASE / "samples", BASE / "output"
FUZZY_CUTOFF = 0.85
KEYWORDS = {
    "drug": ["drug", "medication", "medicine", "compound"],
    "phenotype": ["phenotype", "condition", "trait", "symptom"],
    "disease": ["disease", "diagnosis"],
    "ethnicity": ["ethnicity", "ethnic", "ancestry", "race"],
}
DEFAULTS = {
    "drug": ["chebi"], "phenotype": ["hp", "mondo"],
    "disease": ["mondo", "doid"], "ethnicity": ["hancestro", "afpo"],
}
FAILED = []


def load_table(path, delimiter=None):
    """Return (headers, rows, delimiter); rows are dicts and blank rows are skipped."""
    path = Path(path); suffix = path.suffix.lower()
    if suffix == ".xls":
        raise ValueError("Legacy .xls files are not supported; re-save the workbook as .xlsx or .xlsm.")
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError as e:
            raise RuntimeError("Excel support requires openpyxl; install it with: pip install openpyxl") from e
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        values = list(ws.iter_rows(values_only=True))
        wb.close()
        if not values: return [], [], None
        headers = [str(x).strip() if x is not None else "" for x in values[0]]
        rows = []
        for vals in values[1:]:
            vals = list(vals) + [None] * max(0, len(headers)-len(vals))
            if all(v is None or str(v).strip() == "" for v in vals): continue
            rows.append({h: vals[i] for i, h in enumerate(headers)})
        return headers, rows, None
    if suffix not in (".csv", ".tsv", ".txt"):
        raise ValueError("Unsupported input format. Use .csv, .tsv, .txt, .xlsx, or .xlsm.")
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        sample = f.read(8192); f.seek(0)
        delim = delimiter or ("\t" if suffix == ".tsv" else None)
        if delim is None:
            try: delim = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
            except csv.Error: delim = ","
        reader = csv.reader(f, delimiter=delim)
        try: headers = next(reader)
        except StopIteration: return [], [], delim
        headers = [str(h).strip() for h in headers]
        rows = []
        for vals in reader:
            if not vals or all(str(v).strip() == "" for v in vals): continue
            vals = vals + [""] * max(0, len(headers)-len(vals))
            rows.append({h: vals[i] for i, h in enumerate(headers)})
        return headers, rows, delim


def save_table(path, headers, rows, delim=None):
    path = Path(path); suffix = path.suffix.lower()
    if suffix == ".xls": raise ValueError("Legacy .xls output is not supported; use .xlsx or .xlsm.")
    if suffix in (".xlsx", ".xlsm"):
        try: from openpyxl import Workbook
        except ImportError as e: raise RuntimeError("Excel support requires openpyxl; install it with: pip install openpyxl") from e
        wb = Workbook(); ws = wb.active; ws.title = "Resolved"
        ws.append(headers)
        for row in rows: ws.append([row.get(h, "") for h in headers])
        wb.save(path); return
    if suffix not in (".csv", ".tsv", ".txt"): raise ValueError("Unsupported output format.")
    d = delim or ("\t" if suffix == ".tsv" else ",")
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=d); w.writerow(headers)
        for row in rows: w.writerow([row.get(h, "") for h in headers])


def norm(s): return re.sub(r"\s+", " ", str(s if s is not None else "").strip()).casefold()
def text(s): return "" if s is None else str(s).strip()

def clean_syns(syns, label):
    seen, out = set(), []
    for s in syns or []:
        s = text(s); k = norm(s)
        if s and k != norm(label) and k not in seen: seen.add(k); out.append(s)
    return out

def get_json(path, params):
    url = f"{OLS}/{path}?{urllib.parse.urlencode(params)}"; last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept":"application/json"})
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e; time.sleep(1 + attempt)
    FAILED.append((url, str(last))); return None

def best_in_ontology(term, ont, fuzzy=True):
    t = norm(term)
    if not t: return None
    data = get_json("search", {"q":term,"ontology":ont,"exact":"true","rows":20,"queryFields":"label,synonym","fieldList":"label,synonym,obo_id,iri,short_form"})
    if data is None: return None
    docs = data.get("response", {}).get("docs", [])
    for d in docs:
        if norm(d.get("label")) == t: return (0, 1.0, d)
    for d in docs:
        if any(norm(s) == t for s in d.get("synonym") or []): return (1, 1.0, d)
    if not fuzzy: return None
    data = get_json("search", {"q":term,"ontology":ont,"rows":25,"fieldList":"label,synonym,obo_id,iri,short_form"})
    if data is None: return None
    top = None
    for d in data.get("response", {}).get("docs", []):
        names = [d.get("label")] + list(d.get("synonym") or [])
        score = max((difflib.SequenceMatcher(None,t,norm(n)).ratio() for n in names if n), default=0)
        if score >= FUZZY_CUTOFF and (top is None or score > top[1]): top = (2, score, d)
    return top

def resolve(term, onts, prefer_best, fuzzy):
    found = []
    for i, ont in enumerate(onts):
        r = best_in_ontology(term, ont, fuzzy)
        if r is None: continue
        if not prefer_best and r[0] in (0,1): return r[2], ("matched" if r[0] == 0 else "synonym")
        found.append((r[0], -r[1], i, r[2]))
    if not found: return None, "unmatched"
    rank, _, _, doc = min(found, key=lambda x:x[:3])
    return doc, ("matched", "synonym", "fuzzy")[rank]

def split_cell(value, enabled):
    s = text(value)
    return [p.strip() for p in re.split(r"[;,|]\s*", s) if p.strip()] if enabled else ([s] if s else [])

def detect_columns(headers, forced=None):
    if forced:
        missing = [h for h in forced if h not in headers]
        if missing: raise ValueError("Column(s) not found: " + ", ".join(missing))
        return {"drug": forced}
    cols = {}
    for h in headers:
        hl = h.casefold()
        if hl.endswith("_onto_code") or hl.endswith("_onto_term"):
            continue
        for cat, words in KEYWORDS.items():
            if any(w in hl for w in words): cols.setdefault(cat, []).append(h); break
    if not cols and headers: cols = {"drug": [headers[0]]}; print(f"No matching headers; treating '{headers[0]}' as a drug column.")
    return cols

def parse_ontology_args(items):
    out = {}
    for item in items or []:
        if "=" not in item: raise ValueError(f"--ontology expects category=ont1,ont2 (got '{item}')")
        cat, onts = item.split("=",1); cat = cat.strip().lower()
        if cat not in DEFAULTS: raise ValueError(f"Unknown category '{cat}'. Use: {', '.join(DEFAULTS)}")
        out[cat] = [o.strip().lower() for o in onts.split(",") if o.strip()]
    return out

def find_input(name):
    p = Path(name)
    if p.exists(): return p
    if (SAMPLES/name).exists(): return SAMPLES/name
    raise ValueError(f"Input file not found: {name} (also looked in {SAMPLES})")

def main():
    ap = argparse.ArgumentParser(description="Resolve terms in CSV/TSV/TXT/Excel via EBI OLS4.")
    ap.add_argument("input"); ap.add_argument("--ontology", action="append")
    ap.add_argument("--prefer", choices=["order","best"], default="order")
    ap.add_argument("--no-fuzzy", action="store_true"); ap.add_argument("--split", action="store_true")
    ap.add_argument("--overwrite", action="store_true"); ap.add_argument("--column", action="append", help="force column (repeatable)")
    ap.add_argument("--workers", type=int, default=6); ap.add_argument("--output")
    ap.add_argument("--delimiter", help="force delimiter for text input, e.g. ';' or tab")
    args = ap.parse_args()
    try:
        path = find_input(args.input)
        delim = "\t" if args.delimiter == "tab" else args.delimiter
        headers, rows, input_delim = load_table(path, delim)
        if not headers: raise ValueError("Input has no header row.")
        cols = detect_columns(headers, args.column)
        for cat, hs in cols.items(): print(f"{cat}: {', '.join(hs)}")
        onts = {**DEFAULTS, **parse_ontology_args(args.ontology)}
        jobs, seen = [], set()
        for cat, hs in cols.items():
            for row in rows:
                for h in hs:
                    for term in split_cell(row.get(h), args.split):
                        key = (cat, norm(term))
                        if key not in seen: seen.add(key); jobs.append((cat, term))
        def work(job):
            cat, term = job
            doc, status = resolve(term, onts[cat], args.prefer == "best", not args.no_fuzzy)
            return cat, term, doc, status
        print(f"Resolving {len(jobs)} unique terms...")
        with ThreadPoolExecutor(max_workers=max(1,args.workers)) as ex: done = list(ex.map(work, jobs))
        lookup = {(cat, norm(term)): (doc,status) for (cat,term,doc,status) in done}
        out_headers = list(headers); used = set(out_headers)
        mappings = {}
        for cat, hs in cols.items():
            for h in hs:
                code, term = f"{h}_onto_code", f"{h}_onto_term"
                mappings[h] = (code,term)
                if code not in used: out_headers.insert(out_headers.index(h)+1, code); used.add(code)
                if term not in used: out_headers.insert(out_headers.index(code)+1, term); used.add(term)
        fuzzy_rows=[]; unmatched=[]
        for row in rows:
            for cat, hs in cols.items():
                for h in hs:
                    code_h, term_h = mappings[h]; original = row.get(h)
                    existing_code, existing_term = text(row.get(code_h)), text(row.get(term_h))
                    if not args.overwrite and (existing_code or existing_term): continue
                    parts = split_cell(original, args.split); resolved=[]
                    for part in parts:
                        doc,status = lookup.get((cat,norm(part)),(None,"unmatched"))
                        if doc:
                            label=text(doc.get("label")); oid=text(doc.get("obo_id") or doc.get("short_form") or doc.get("iri")); resolved.append((oid,label))
                            if status == "fuzzy": fuzzy_rows.append((part,label,oid))
                        else: unmatched.append((cat,part))
                    row[code_h] = " | ".join(x[0] for x in resolved); row[term_h] = " | ".join(x[1] for x in resolved)
        OUTPUT.mkdir(exist_ok=True)
        out_path = Path(args.output) if args.output else OUTPUT / f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}_resolved{path.suffix.lower()}"
        save_table(out_path, out_headers, rows, input_delim)
        terms_path = out_path.parent / f"{out_path.stem}_terms.csv"
        with terms_path.open("w", newline="", encoding="utf-8") as f:
            w=csv.writer(f); w.writerow(["child_term","canonical_match","ontology_id","category","synonyms","status"])
            for cat,term,doc,status in done:
                w.writerow([term, text(doc.get("label")) if doc else "", text(doc.get("obo_id") or doc.get("short_form") or doc.get("iri")) if doc else "", cat, " | ".join(clean_syns(doc.get("synonym"),doc.get("label"))) if doc else "", status])
        print(f"\nWrote {out_path}\nWrote {terms_path}")
        print(f"fuzzy: {len(fuzzy_rows)}, unmatched: {len(unmatched)}")
        if fuzzy_rows: print("Fuzzy matches (please check before DB import):", *[f"\n  {a!r} -> {b} ({c})" for a,b,c in fuzzy_rows])
        if FAILED: print(f"WARNING: {len(FAILED)} request(s) failed; some unmatched terms may be wrong.")
    except (ValueError, RuntimeError, OSError) as e: ap.error(str(e))

if __name__ == "__main__": main()
