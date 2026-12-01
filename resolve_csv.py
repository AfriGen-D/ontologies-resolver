#!/usr/bin/env python3
"""
resolve_csv.py - resolve phenotype/trait and ethnicity terms to ontology IDs.

Resolution order per term:
  1. --mappings file (your manual fixes)      status: mapped
  -  pharmacogenomic sentences (not terms)    status: pgx_statement (note: drug=...)
  2. GWAS Catalog trait->EFO mappings         status: gwas  (gwas_multi = several IDs, review)
  3. OLS4 exact label match                   status: exact
  4. OLS4 match after normalisation           status: normalized
  5. OLS4 synonym match                       status: synonym
  6. MeSH-style rewrites (GWAS/OLS, strict)   status: rescued <- quick check
  7. OLS4 fuzzy match (if enabled)            status: fuzzy   <- review these
  otherwise                                   status: unmatched / error

Examples:
  python3 resolve_csv.py file.xlsx --gwas auto
  python3 resolve_csv.py file.csv --gwas auto --eth-split ','
  python3 resolve_csv.py file.xlsx --gwas auto --mappings fixes.csv \
      --ontology phenotype=efo,hp,mondo,doid --ontology ethnicity=hancestro,afpo
  python3 resolve_csv.py file.csv --no-fuzzy --no-rescue --pheno-cols "Trait" --eth-cols "Ancestry"
"""
import warnings
warnings.filterwarnings("ignore", message=".*OpenSSL.*")

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher

try:
    import pandas as pd
    import requests
except ImportError as e:
    sys.exit("Missing package: %s\nRun: pip install pandas requests openpyxl" % e.name)

# ---------------------------------------------------------------- settings
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OLS_SEARCH = "https://www.ebi.ac.uk/ols4/api/search"
GWAS_FILE = os.path.join(SCRIPT_DIR, "gwas-catalog-trait-mappings.tsv")
GWAS_URLS = [
    "https://ftp.ebi.ac.uk/pub/databases/gwas/releases/latest/gwas-catalog-trait-mappings.tsv",
    "https://www.ebi.ac.uk/gwas/api/search/downloads/trait_mappings",
]
CACHE_FILE = os.path.join(SCRIPT_DIR, ".ols_cache_v3.json")
DEFAULT_ONTS = {
    "phenotype": ["efo", "mondo", "hp", "doid"],
    "ethnicity": ["hancestro", "afpo"],
}
PHENO_RE = re.compile(r"\b(phenotype|trait|disease|condition|outcome|diagnos)\w*")
ETH_RE = re.compile(r"\b(ethnic|ancestr|race)\w*")
# NEW: pharmacogenomic sentences ("... is associated with decreased dose of warfarin ...")
PGX_RE = re.compile(r"\b(?:is|are)(?: not)? associated with\b", re.I)
DRUG_RE = re.compile(r"\b(?:dose|metabolism|concentrations?|clearance|response|exposure|"
                     r"toxicity|efficacy|levels?) (?:of|to) ([A-Za-z][\w-]+)", re.I)
# Output column suffixes — always Gen2Phen convention.
# If the file already has _onto_code / _onto_term, they are filled in place.
# If not, they are created.
SUFFIXES = ("_onto_code", "_onto_term", "_match_status")
# NEW: NR / not reported etc. are treated as empty
EMPTY_VALUES = {"", "na", "n/a", "nan", "none", "null", "-",
                "nr", "not reported", "unknown", "not available"}
HEADERS = {"Accept": "application/json", "User-Agent": "resolve_csv.py"}
REVIEW_STATUSES = {"fuzzy", "gwas_multi", "rescued", "unmatched", "error"}

# ---------------------------------------------------------------- text helpers
def norm_basic(s):
    """Lowercase and collapse whitespace."""
    return re.sub(r"\s+", " ", str(s)).strip().lower()

def norm_full(s):
    """Also unify dashes and '&', and drop punctuation."""
    s = norm_basic(s).replace("&", " and ")
    s = re.sub(r"[\u2010-\u2015]", "-", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def uri_to_id(uri):
    """http://www.ebi.ac.uk/efo/EFO_0004340 -> EFO:0004340"""
    last = uri.strip().rstrip("/").rsplit("/", 1)[-1].split("#")[-1]
    return last.replace("_", ":", 1) if "_" in last else last

# ---------------------------------------------------------------- MeSH rewrites
MESH_SWAPS = [
    (r"\bneoplasms?\b", "cancer"),
    (r"\bcarcinomas?\b", "cancer"),
    (r"\bneoplasms?\b", "tumor"),
    (r"\bdiseases\b", "disease"),
    (r"\bdisorders\b", "disorder"),
    (r"\bsyndromes\b", "syndrome"),
    (r"\binfections\b", "infection"),
]

def _mesh_clean(term):
    t = re.sub(r"\[.*?\]", " ", term)            # [brackets]
    t = re.sub(r"\(.*?\)", " ", t)                # (qualifiers)
    t = re.sub(r"\bNOS\b", " ", t, flags=re.I)    # not otherwise specified
    return re.sub(r"\s+", " ", t).strip(" ,;-")

def _mesh_uninvert(term):
    """'Neoplasms, Breast' -> 'Breast Neoplasms'"""
    parts = [p.strip() for p in term.split(",") if p.strip()]
    return " ".join(reversed(parts)) if len(parts) >= 2 else None

def mesh_candidates(term):
    """Rewritten versions of term, most likely first, no duplicates.
    Never drops words (no 'Breast Neoplasms' -> 'Neoplasms')."""
    seen = {norm_full(term)}
    out = []

    def add(t):
        if t:
            t = re.sub(r"\s+", " ", t).strip(" ,;-")
            if t and norm_full(t) not in seen:
                seen.add(norm_full(t))
                out.append(t)

    cleaned = _mesh_clean(term)
    add(cleaned)
    uninv = _mesh_uninvert(cleaned)
    add(uninv)
    for base in [b for b in (uninv, cleaned) if b]:
        for pattern, repl in MESH_SWAPS:
            if re.search(pattern, base, flags=re.I):
                add(re.sub(pattern, repl, base, flags=re.I))
    return out

# ---------------------------------------------------------------- cache
_cache = {}
_cache_lock = threading.Lock()

def load_cache():
    global _cache
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            _cache = json.load(f)
        print("  Loaded OLS cache: %d entries" % len(_cache))
    except FileNotFoundError:
        _cache = {}
    except Exception:
        print("  WARNING: cache file unreadable; starting fresh.")
        _cache = {}

def save_cache():
    with _cache_lock:
        data = dict(_cache)
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, CACHE_FILE)

# ---------------------------------------------------------------- OLS
_tls = threading.local()

def _session():
    s = getattr(_tls, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        _tls.s = s
    return s

def _slim(doc):
    syn = doc.get("synonym") or []
    if isinstance(syn, str):
        syn = [syn]
    oid = doc.get("obo_id") or (doc.get("short_form") or "").replace("_", ":", 1)
    return {
        "id": oid,
        "label": doc.get("label") or "",
        "synonyms": [x for x in syn if x],
        "ontology": (doc.get("ontology_name") or "").lower(),
        "defining": bool(doc.get("is_defining_ontology", True)),
    }

def ols_search(query, onts, retries=4):
    key = "%s|%s" % (",".join(onts), query.lower())
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    params = {
        "q": query,
        "ontology": ",".join(onts),
        "rows": 50,
        "queryFields": "label,synonym",
        "fieldList": "iri,label,obo_id,short_form,synonym,ontology_name,is_defining_ontology",
        "obsoletes": "false",
    }
    last = None
    for attempt in range(retries):
        try:
            r = _session().get(OLS_SEARCH, params=params, timeout=30)
            if r.status_code == 200:
                docs = [_slim(d) for d in r.json().get("response", {}).get("docs", [])]
                docs = [d for d in docs if d["id"] and d["label"]]
                with _cache_lock:
                    _cache[key] = docs
                return docs
            last = "HTTP %d" % r.status_code
            if r.status_code not in (429, 500, 502, 503, 504):
                break
        except (requests.RequestException, ValueError) as e:
            last = type(e).__name__
        time.sleep(2 ** attempt)
    raise RuntimeError(last or "unknown error")

def match_docs(term, docs, onts, fuzzy, cutoff):
    b, f = norm_basic(term), norm_full(term)

    def rank(d):  # defining ontology first, then user's ontology order
        o = d["ontology"]
        return (0 if d["defining"] else 1, onts.index(o) if o in onts else len(onts))

    docs = sorted(docs, key=rank)
    for d in docs:
        if norm_basic(d["label"]) == b:
            return d, "exact", 1.0
    for d in docs:
        if norm_full(d["label"]) == f:
            return d, "normalized", 1.0
    for d in docs:
        if any(norm_full(s) == f for s in d["synonyms"]):
            return d, "synonym", 1.0
    if fuzzy:
        best, score = None, 0.0
        for d in docs:
            for cand in [d["label"]] + d["synonyms"]:
                sc = SequenceMatcher(None, f, norm_full(cand)).ratio()
                if sc > score + 1e-9:
                    best, score = d, sc
        if best and score >= cutoff:
            return best, "fuzzy", score
    return None, None, 0.0

# ---------------------------------------------------------------- loaders
def load_mappings(path):
    if not path:
        return {}
    if not os.path.exists(path):
        sys.exit("ERROR: mappings file not found: %s" % path)
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    lc = {c.lower().strip(): c for c in df.columns}
    for need in ("input_term", "id"):
        if need not in lc:
            sys.exit("ERROR: mappings file needs columns type,input_term,id,label")
    out = {}
    for _, row in df.iterrows():
        term = row[lc["input_term"]].strip()
        if not term:
            continue
        kind = row[lc["type"]].strip().lower() if "type" in lc else ""
        kind = kind if kind in ("phenotype", "ethnicity") else "any"
        label = row[lc["label"]].strip() if "label" in lc else ""
        out[(kind, norm_basic(term))] = (row[lc["id"]].strip(), label)
    print("  Loaded %d manual mappings" % len(out))
    return out

def load_gwas(arg):
    if not arg or arg.lower() in ("off", "none", "no"):
        return {}
    path = arg
    if arg.lower() == "auto":
        path = GWAS_FILE
        if not os.path.exists(path) or os.path.getsize(path) < 1000:
            print("  Downloading GWAS Catalog trait mappings ...")
            ok = False
            for url in GWAS_URLS:
                try:
                    r = requests.get(url, timeout=180, headers={"User-Agent": HEADERS["User-Agent"]})
                    head = r.content[:3000].decode("utf-8", "ignore").lower()
                    if r.status_code == 200 and "efo uri" in head:
                        tmp = path + ".part"
                        with open(tmp, "wb") as f:
                            f.write(r.content)
                        os.replace(tmp, path)   # never leaves a half-written file
                        ok = True
                        break
                    print("    %s -> not a valid mappings file (HTTP %s)" % (url, r.status_code))
                except Exception as e:
                    print("    %s -> failed (%s)" % (url, type(e).__name__))
            if not ok:
                print("  WARNING: GWAS mappings download failed; continuing without them.")
                return {}
    elif not os.path.exists(path):
        print("  WARNING: GWAS file not found: %s; continuing without it." % path)
        return {}

    try:
        df = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, on_bad_lines="skip")
    except Exception as e:
        print("  WARNING: could not read GWAS file (%s); continuing without it." % e)
        return {}
    lc = {c.lower().strip(): c for c in df.columns}
    tcol = lc.get("disease trait") or lc.get("reported trait")
    ucol = lc.get("efo uri")
    lcol = lc.get("efo term")
    if not tcol or not ucol:
        print("  WARNING: unexpected GWAS file columns: %s" % list(df.columns))
        return {}

    gw = defaultdict(list)
    for _, row in df.iterrows():
        trait = row[tcol].strip()
        uris = [u.strip() for u in row[ucol].split(",") if u.strip()]
        if not trait or not uris:
            continue
        labels = [x.strip() for x in row[lcol].split(",")] if lcol else []
        if len(labels) != len(uris):
            labels = [row[lcol].strip() if lcol else ""] * len(uris)
        for uri, lab in zip(uris, labels):
            pair = (uri_to_id(uri), lab)
            for key in {norm_basic(trait), norm_full(trait)}:
                if pair not in gw[key]:
                    gw[key].append(pair)
    print("  Loaded GWAS mappings: %d traits" % len(gw))
    return dict(gw)

# ---------------------------------------------------------------- input helpers
def find_input(name):
    for p in (name, os.path.join(SCRIPT_DIR, name)):
        if os.path.exists(p):
            return p
    sys.exit("ERROR: input file not found: %s" % name)

def read_table(path, sheet=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        df = pd.read_excel(path, sheet_name=sheet if sheet else 0, dtype=str)
        return df.fillna("")
    sep = "\t" if ext in (".tsv", ".txt") else ","
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, encoding=enc)
        except UnicodeDecodeError:
            continue
    sys.exit("ERROR: could not decode %s" % path)

def parse_ontology_args(items):
    onts = {k: list(v) for k, v in DEFAULT_ONTS.items()}
    for item in items or []:
        if "=" not in item:
            sys.exit("ERROR: --ontology must look like phenotype=efo,hp")
        kind, vals = item.split("=", 1)
        kind = kind.strip().lower()
        if kind not in onts:
            sys.exit("ERROR: --ontology type must be 'phenotype' or 'ethnicity'")
        onts[kind] = [v.strip().lower() for v in vals.split(",") if v.strip()]
    return onts

def pick_cols(df, explicit, regex):
    if explicit:
        cols = [c.strip() for c in explicit.split(",") if c.strip()]
        missing = [c for c in cols if c not in df.columns]
        if missing:
            sys.exit("ERROR: column(s) not found: %s\nAvailable: %s" % (missing, list(df.columns)))
        return cols
    return [c for c in df.columns
            if not str(c).endswith(SUFFIXES)
            and regex.search(str(c).lower().replace("_", " "))]

# ---------------------------------------------------------------- resolver
def gwas_lookup(term, gwas):
    hits = gwas.get(norm_basic(term)) or gwas.get(norm_full(term))
    if not hits:
        return None
    ids = "; ".join(h[0] for h in hits)
    labels = "; ".join(h[1] for h in hits)
    return ids, labels, ("gwas" if len(hits) == 1 else "gwas_multi")

def ols_docs(term, onts):
    """OLS search on the term and its normalised form; de-duplicated docs."""
    queries = [term.strip()]
    if norm_full(term) and norm_full(term) != norm_basic(term):
        queries.append(norm_full(term))
    docs, seen = [], set()
    for q in queries:
        for d in ols_search(q, onts):
            if d["id"] not in seen:
                seen.add(d["id"])
                docs.append(d)
    return docs

def resolve_term(kind, term, onts, manual, gwas, fuzzy, cutoff, rescue=True):
    """Returns (id, label, status, note)."""
    k = norm_basic(term)
    for key in ((kind, k), ("any", k)):
        if key in manual:
            mid, mlabel = manual[key]
            return mid, mlabel, "mapped", "manual"

    # NEW: pharmacogenomic sentences are not ontology terms; tag them, keep the drug
    if kind == "phenotype" and PGX_RE.search(term):
        m = DRUG_RE.search(term)
        return "", "", "pgx_statement", ("drug=" + m.group(1).lower()) if m else ""

    if kind == "phenotype" and gwas:
        g = gwas_lookup(term, gwas)
        if g:
            return g[0], g[1], g[2], ""

    try:
        docs = ols_docs(term, onts[kind])
    except Exception as e:
        return "", "", "error", str(e)

    # strict match on the original term
    d, status, _ = match_docs(term, docs, onts[kind], False, cutoff)
    if d:
        return d["id"], d["label"], status, ""

    # MeSH-style rewrites, strict matching only (never fuzzy)
    if rescue and kind == "phenotype":
        for alt in mesh_candidates(term):
            if gwas:
                g = gwas_lookup(alt, gwas)
                if g:
                    return g[0], g[1], "rescued", "via '%s' (%s)" % (alt, g[2])
            try:
                alt_docs = ols_docs(alt, onts[kind])
            except Exception:
                continue
            d, st, _ = match_docs(alt, alt_docs, onts[kind], False, cutoff)
            if d:
                return d["id"], d["label"], "rescued", "via '%s' (%s)" % (alt, st)

    # fuzzy on the original term, last resort
    if fuzzy:
        d, status, score = match_docs(term, docs, onts[kind], True, cutoff)
        if d:
            return d["id"], d["label"], status, "score=%.2f" % score
    return "", "", "unmatched", ""

def split_cell(value, sep):
    value = str(value).strip()
    if norm_basic(value) in EMPTY_VALUES:
        return []
    if sep:
        return [t.strip() for t in value.split(sep)
                if t.strip() and norm_basic(t) not in EMPTY_VALUES]
    return [value]

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Resolve phenotype/ethnicity terms via OLS4.")
    ap.add_argument("file")
    ap.add_argument("--ontology", action="append",
                    help="e.g. phenotype=efo,hp,mondo  (repeatable)")
    ap.add_argument("--mappings", help="CSV with type,input_term,id,label")
    ap.add_argument("--gwas", default=None,
                    help="'auto', 'off', or path to gwas-catalog-trait-mappings.tsv")
    ap.add_argument("--no-fuzzy", action="store_true")
    ap.add_argument("--no-rescue", action="store_true",
                    help="disable MeSH-style rewrites")
    ap.add_argument("--fuzzy-cutoff", type=float, default=0.88,
                    help="0-1, higher = stricter (default 0.88)")
    ap.add_argument("--pheno-cols", help="comma-separated phenotype column names")
    ap.add_argument("--eth-cols", help="comma-separated ethnicity column names")
    ap.add_argument("--split", default=None,
                    help="split cells with several terms, e.g. --split ';'")
    # NEW
    ap.add_argument("--eth-split", default=None,
                    help="separator for ethnicity cells only, e.g. --eth-split ','")
    ap.add_argument("--sheet", default=None, help="Excel sheet name (default: first)")
    ap.add_argument("--workers", type=int, default=4, help="parallel OLS requests (default 4)")
    ap.add_argument("--outdir", default="output")
    args = ap.parse_args()

    path = find_input(args.file)
    print("Reading %s" % path)
    df = read_table(path, args.sheet)
    print("  %d rows, %d columns" % (len(df), len(df.columns)))

    onts = parse_ontology_args(args.ontology)
    fuzzy = not args.no_fuzzy
    rescue = not args.no_rescue

    pcols = pick_cols(df, args.pheno_cols, PHENO_RE)
    ecols = [c for c in pick_cols(df, args.eth_cols, ETH_RE) if c not in pcols]
    if not pcols and not ecols:
        sys.exit("ERROR: no phenotype/ethnicity columns detected.\n"
                 "Use --pheno-cols / --eth-cols. Available: %s" % list(df.columns))
    print("  Phenotype columns: %s" % (pcols or "none"))
    print("  Ethnicity columns: %s" % (ecols or "none"))
    print("  Ontologies: phenotype=%s ethnicity=%s" %
          (",".join(onts["phenotype"]), ",".join(onts["ethnicity"])))
    print("  MeSH rescue: %s   Fuzzy: %s" % ("on" if rescue else "off", "on" if fuzzy else "off"))
    print("  Split: phenotype=%r ethnicity=%r" % (args.split, args.eth_split))
    cols = [(c, "phenotype") for c in pcols] + [(c, "ethnicity") for c in ecols]

    def sep_for(kind):  # NEW
        return args.eth_split if kind == "ethnicity" else args.split

    manual = load_mappings(args.mappings)
    gwas = load_gwas(args.gwas)
    load_cache()

    # Make sure output columns exist right after each source column.
    # Uses _onto_code / _onto_term (Gen2Phen convention) — if they already
    # exist in the file they are filled in place; if not they are created.
    for c, _ in cols:
        pos = list(df.columns).index(c)
        for j, suffix in enumerate(SUFFIXES):
            name = c + suffix
            if name not in df.columns:
                df.insert(pos + 1 + j, name, "")

    # collect unique terms
    counts = Counter()
    for c, kind in cols:
        for v in df[c]:
            for t in split_cell(v, sep_for(kind)):
                counts[(kind, t)] += 1
    print("Resolving %d unique terms ..." % len(counts))

    results = {}
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            futs = {ex.submit(resolve_term, kind, t, onts, manual, gwas, fuzzy,
                              args.fuzzy_cutoff, rescue): (kind, t) for kind, t in counts}
            for i, fut in enumerate(as_completed(futs), 1):
                results[futs[fut]] = fut.result()
                if i % 25 == 0 or i == len(futs):
                    print("  %d/%d" % (i, len(futs)), flush=True)
                if i % 200 == 0:
                    save_cache()
    except KeyboardInterrupt:
        save_cache()
        sys.exit("\nInterrupted. Cache saved; re-run to continue where you left off.")
    save_cache()

    # fill output columns
    for c, kind in cols:
        ids, labels, stats = [], [], []
        for v in df[c]:
            terms = split_cell(v, sep_for(kind))
            res = [results[(kind, t)] for t in terms]
            ids.append(" | ".join(r[0] for r in res))
            labels.append(" | ".join(r[1] for r in res))
            stats.append(" | ".join(r[2] for r in res))
        df[c + SUFFIXES[0]] = ids
        df[c + SUFFIXES[1]] = labels
        df[c + SUFFIXES[2]] = stats

    # write outputs
    os.makedirs(args.outdir, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(path))
    if ext.lower() in (".xlsx", ".xlsm", ".xls"):
        out = os.path.join(args.outdir, stem + "_resolved.xlsx")
        df.to_excel(out, index=False)
    else:
        out = os.path.join(args.outdir, stem + "_resolved.csv")
        df.to_csv(out, index=False)

    rows = [{"type": k, "input_term": t, "id": r[0], "label": r[1],
             "status": r[2], "note": r[3], "occurrences": counts[(k, t)]}
            for (k, t), r in results.items()]
    terms_df = pd.DataFrame(rows, columns=["type", "input_term", "id", "label",
                                           "status", "note", "occurrences"])
    terms_df = terms_df.sort_values(["status", "type", "input_term"])
    terms_out = os.path.join(args.outdir, stem + "_terms.csv")
    terms_df.to_csv(terms_out, index=False)
    review = terms_df[terms_df["status"].isin(REVIEW_STATUSES)]
    review_out = os.path.join(args.outdir, stem + "_review.csv")
    review.to_csv(review_out, index=False)

    # summary
    print("\nSummary (unique terms):")
    for s, n in Counter(r[2] for r in results.values()).most_common():
        print("  %-13s %d" % (s, n))
    print("\nWrote:")
    print("  %s   (your file + ontology columns)" % out)
    print("  %s   (every unique term)" % terms_out)
    print("  %s   (%d terms to check)" % (review_out, len(review)))
    if (terms_df["status"] == "error").any():
        print("\nSome lookups failed (network/OLS). Re-run; cached results are reused.")

if __name__ == "__main__":
    main()