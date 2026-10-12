#!/usr/bin/env python3
"""Resolve drug, phenotype and ethnicity terms from a CSV/TSV against EBI OLS4.

Standard library only (Python 3.8+). Nothing is hardcoded: every result
comes live from the OLS4 API.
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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

OLS = "https://www.ebi.ac.uk/ols4/api"
BASE = Path(__file__).resolve().parent
SAMPLES = BASE / "samples"
OUTPUT = BASE / "output"
FUZZY_CUTOFF = 0.85

# Header keyword -> category
KEYWORDS = {
    "drug": ["drug", "medication", "medicine", "compound"],
    "phenotype": ["phenotype", "disease", "condition", "diagnosis", "trait"],
    "ethnicity": ["ethnicity", "ethnic", "ancestry", "race"],
}
# Default ontologies (OLS ontology IDs), tried in this order
DEFAULTS = {
    "drug": ["chebi"],
    "phenotype": ["mondo", "hp", "efo"],
    "ethnicity": ["hancestro"],
}

FAILED = []  # requests that errored, reported in the summary


def get_json(path, params):
    url = f"{OLS}/{path}?{urllib.parse.urlencode(params)}"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
            time.sleep(1 + attempt)
    FAILED.append((url, str(last)))
    return None


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip()).casefold()


def clean_syns(syns, label):
    seen, out = set(), []
    for s in syns or []:
        s = re.sub(r"\s+", " ", str(s).strip())
        k = s.casefold()
        if s and k != norm(label) and k not in seen:
            seen.add(k)
            out.append(s)
    return out


def best_in_ontology(term, ont, fuzzy=True):
    """Return (rank, score, doc) for the best match in one ontology, or None.

    rank: 0 = exact label, 1 = exact synonym, 2 = fuzzy.
    """
    t = norm(term)
    if not t:
        return None

    # 1) exact search (label or synonym)
    data = get_json("search", {
        "q": term, "ontology": ont, "exact": "true", "rows": 20,
        "queryFields": "label,synonym", "fieldList": "label,synonym,obo_id,iri,short_form",
    })
    if data is None:
        return None
    docs = data.get("response", {}).get("docs", [])
    for d in docs:
        if norm(d.get("label")) == t:
            return (0, 1.0, d)
    for d in docs:
        if any(norm(s) == t for s in d.get("synonym") or []):
            return (1, 1.0, d)
    if not fuzzy:
        return None

    # 2) fuzzy: broader search, score candidates locally
    data = get_json("search", {
        "q": term, "ontology": ont, "rows": 25,
        "fieldList": "label,synonym,obo_id,iri,short_form",
    })
    if data is None:
        return None
    top = None
    for d in data.get("response", {}).get("docs", []):
        names = [d.get("label")] + list(d.get("synonym") or [])
        score = max((difflib.SequenceMatcher(None, t, norm(n)).ratio()
                     for n in names if n), default=0)
        if score >= FUZZY_CUTOFF and (top is None or score > top[1]):
            top = (2, score, d)
    return top


def resolve(term, ontologies, prefer_best, fuzzy):
    results = []
    for i, ont in enumerate(ontologies):
        r = best_in_ontology(term, ont, fuzzy)
        if r is None:
            continue
        if not prefer_best and r[0] in (0, 1):
            return r[2], ("matched" if r[0] == 0 else "synonym")
        results.append((r[0], -r[1], i, r[2]))  # lower sorts better
    if not results:
        return None, "unmatched"
    rank, _, _, doc = min(results, key=lambda x: x[:3])
    return doc, ("matched", "synonym", "fuzzy")[rank]


def detect_columns(headers):
    cols = {}
    for h in headers:
        for cat, words in KEYWORDS.items():
            if any(w in h.casefold() for w in words):
                cols.setdefault(cat, []).append(h)
                break
    return cols


def find_input(name):
    p = Path(name)
    if p.exists():
        return p
    if (SAMPLES / name).exists():
        return SAMPLES / name
    sys.exit(f"Input file not found: {name} (also looked in {SAMPLES})")


def parse_ontology_args(items):
    out = {}
    for item in items or []:
        if "=" not in item:
            sys.exit(f"--ontology expects category=ont1,ont2 (got '{item}')")
        cat, onts = item.split("=", 1)
        cat = cat.strip().lower()
        if cat not in DEFAULTS:
            sys.exit(f"Unknown category '{cat}'. Use: {', '.join(DEFAULTS)}")
        out[cat] = [o.strip().lower() for o in onts.split(",") if o.strip()]
    return out


def main():
    ap = argparse.ArgumentParser(description="Resolve terms in a CSV/TSV via EBI OLS4.")
    ap.add_argument("input", help="file name (looked up in samples/) or path")
    ap.add_argument("--ontology", action="append",
                    help="override ontologies, e.g. drug=chebi,dron (repeatable)")
    ap.add_argument("--prefer", choices=["order", "best"], default="order",
                    help="order: stop at first ontology with an exact match; "
                         "best: take the most exact match from any ontology")
    ap.add_argument("--no-fuzzy", action="store_true", help="exact matches only")
    ap.add_argument("--workers", type=int, default=6, help="parallel lookups")
    ap.add_argument("--output", help="output CSV path")
    args = ap.parse_args()

    path = find_input(args.input)
    with open(path, newline="", encoding="utf-8-sig") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(f, dialect=dialect)
        headers = reader.fieldnames or []
        rows = list(reader)

    cols = detect_columns(headers)
    if not cols:
        cols = {"drug": [headers[0]]}
        print(f"No matching headers; treating '{headers[0]}' as a drug column.")
    for cat, hs in cols.items():
        print(f"{cat}: {', '.join(hs)}")

    onts = {**DEFAULTS, **parse_ontology_args(args.ontology)}

    # unique terms per category, in first-seen order
    jobs = []
    for cat, hs in cols.items():
        seen = set()
        for row in rows:
            for h in hs:
                v = (row.get(h) or "").strip()
                if v and v.casefold() not in seen:
                    seen.add(v.casefold())
                    jobs.append((cat, v))

    def work(job):
        cat, term = job
        doc, status = resolve(term, onts[cat], args.prefer == "best", not args.no_fuzzy)
        return job, doc, status

    print(f"Resolving {len(jobs)} unique terms...")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        done = list(ex.map(work, jobs))

    OUTPUT.mkdir(exist_ok=True)
    out_path = Path(args.output) if args.output else OUTPUT / (
        f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}_resolved.csv")
    fuzzy_rows, unmatched = [], []
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["child_term", "canonical_match", "ontology_id",
                    "category", "synonyms", "status"])
        for (cat, term), doc, status in done:
            if doc:
                label = doc.get("label", "")
                oid = doc.get("obo_id") or doc.get("short_form") or doc.get("iri", "")
                syns = " | ".join(clean_syns(doc.get("synonym"), label))
                w.writerow([term, label, oid, cat, syns, status])
                if status == "fuzzy":
                    fuzzy_rows.append((term, label, oid))
            else:
                w.writerow([term, "", "", cat, "", "unmatched"])
                unmatched.append((cat, term))

    print(f"\nWrote {out_path}")
    print(f"matched/synonym: {len(done) - len(fuzzy_rows) - len(unmatched)}, "
          f"fuzzy: {len(fuzzy_rows)}, unmatched: {len(unmatched)}")
    if fuzzy_rows:
        print("\nFuzzy matches (please check):")
        for t, l, o in fuzzy_rows:
            print(f"  {t!r} -> {l} ({o})")
    if unmatched:
        print("\nUnmatched:")
        for c, t in unmatched:
            print(f"  [{c}] {t}")
    if FAILED:
        print(f"\nWARNING: {len(FAILED)} request(s) failed; some 'unmatched' "
              "terms may be wrong. Re-run to retry.")


if __name__ == "__main__":
    main()