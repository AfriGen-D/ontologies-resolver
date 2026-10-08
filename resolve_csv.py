#!/usr/bin/env python3
"""
resolve_csv.py - resolve drugs and phenotypes in a CSV file.

Put your CSV files in samples/ (next to this script), run it with the file name,
answer a few questions, and it writes results to output/
(<name> = input file name + date and time of the run, e.g. 1_drugs_20261008_214312):

    <name>_resolved.csv     your rows, with resolved columns after each drug/phenotype column
    <name>_drugs.csv        one row per unique drug: best match, related terms, child terms, synonyms
    <name>_phenotypes.csv   one row per unique phenotype, same layout
    <name>_terms.csv        (optional, --terms) one row per resolved name

Each run gets its own date-time stamp, so earlier results are never overwritten.

Drugs are looked up in ChEBI and phenotypes in EFO / MONDO / DOID / HP, through
the EBI Ontology Lookup Service (OLS4). Other columns are copied unchanged.

Usage:
    python3 resolve_csv.py 1_drugs.csv          # looks for samples/1_drugs.csv
    python3 resolve_csv.py 1_drugs.csv -y       # no questions: auto-detect and go
    python3 resolve_csv.py                      # shows usage and the files in samples/
    python3 resolve_csv.py --help               # all options

Needs Python 3.8+ and internet access. Standard library only: nothing to install.
"""
import argparse
import csv
import difflib
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

__version__ = '1.5.1'

# ═══════════════════════════════════════════════════════════════════
# SETTINGS - edit these to change what gets looked up
# ═══════════════════════════════════════════════════════════════════

OLS_BASE = 'https://www.ebi.ac.uk/ols4/api'
OXO_BASE = 'https://www.ebi.ac.uk/spot/oxo/api'

# OLS4 ontologies searched for each type (lowercase OLS ids).
ONTOLOGIES = {
    'phenotype': ['efo', 'mondo', 'doid', 'hp'],
    'drug': ['chebi'],
}

# Ontologies whose child terms are also collected, and how many levels deep.
# Each level adds one request per matched term. Set to {} to switch off.
# ChEBI children are salts, enantiomers and other forms (e.g. warfarin sodium).
EXPAND_CHILDREN = {'efo': 1, 'mondo': 1, 'chebi': 1}

MAX_SEARCH_HITS = 5      # OLS hits kept per value
MAX_CHILDREN = 20        # child terms fetched per term per level

# Cross-ontology mappings via EBI OxO, only used with --oxo.
OXO_TARGETS = {'phenotype': ['MONDO', 'DOID', 'MeSH', 'UMLS']}
OXO_DISTANCE = 1

REQUEST_TIMEOUT = 15     # seconds per HTTP request
TERM_BUDGET = 30         # max seconds spent on one value
MIN_INTERVAL = 0.12      # seconds between requests (~8/s), to be polite to EBI
RETRIES = 3              # attempts on network errors, 429 and 5xx

# Folders, relative to this script: input CSVs are read from INPUT_DIR and
# results written to OUTPUT_DIR (created if missing). Override with
# --input-dir / --output-dir.
SCRIPT_DIR = Path(__file__).resolve().parent
INPUT_DIR = SCRIPT_DIR / 'samples'
OUTPUT_DIR = SCRIPT_DIR / 'output'

CACHE_FILE = Path.home() / '.cache' / 'resolve_csv' / 'cache.json'
CACHE_TTL = 7 * 86400    # seconds a cached answer is reused

# Header keywords used to guess column types (checked in this order).
AUTO_KEYWORDS = [
    ('phenotype', ('phenotype', 'disease', 'trait', 'condition', 'disorder', 'diagnosis')),
    ('drug', ('drug', 'medication', 'medicine', 'compound', 'chemical')),
]

# ═══════════════════════════════════════════════════════════════════

CATEGORIES = ('drug', 'phenotype')
CSV_SUFFIXES = {'.csv', '.tsv', '.txt'}
SPREADSHEET_SUFFIXES = {'.xlsx', '.xlsm', '.xls', '.ods', '.numbers'}

UTF8 = (getattr(sys.stdout, 'encoding', '') or '').lower().replace('-', '').startswith('utf8')
ARROW = '→' if UTF8 else '->'
MARK_OK, MARK_NONE, MARK_ERR = ('✓', '✗', '!') if UTF8 else ('+', 'x', '!')


class UserError(Exception):
    """A problem to report to the user without a traceback."""


class BudgetExceeded(Exception):
    """Ran out of time for one value."""


# ── Terminal output ─────────────────────────────────────────────────

if os.name == 'nt':
    os.system('')  # enables ANSI colours in Windows 10+ terminals

COLOUR = sys.stdout.isatty() and not os.environ.get('NO_COLOR')


def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if COLOUR else text


def say(msg=''):
    print(msg)


def heading(msg):
    print(paint(msg, '1'))


def info(msg):
    print(paint(msg, '36'))


def warn(msg):
    print(paint(msg, '33'))


def error(msg):
    print(paint(msg, '31'), file=sys.stderr)


def success(msg):
    print(paint(msg, '32'))


class Prompter:
    def __init__(self, interactive):
        self.interactive = interactive

    def ask(self, prompt, default=None):
        if not self.interactive:
            if default is None:
                raise UserError(f"Needs an answer for '{prompt}'. Run in a terminal, or pass it as an option.")
            return default
        suffix = f" [{default}]" if default not in (None, '') else ''
        try:
            answer = input(f"{prompt}{suffix}: ").strip()
        except EOFError:
            raise KeyboardInterrupt
        return answer if answer else (default if default is not None else '')

    def confirm(self, prompt, default=True):
        if not self.interactive:
            return default
        hint = 'Y/n' if default else 'y/N'
        while True:
            a = self.ask(f"{prompt} ({hint})", '').lower()
            if not a:
                return default
            if a in ('y', 'yes'):
                return True
            if a in ('n', 'no'):
                return False
            warn("Please answer y or n.")


def clean_path(raw):
    """Handle pasted or dragged-in paths: surrounding quotes, escaped spaces, ~."""
    p = (raw or '').strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in '\'"':
        p = p[1:-1]
    if os.name != 'nt':
        p = p.replace('\\ ', ' ')
    return Path(p).expanduser()


# ── HTTP with cache, rate limit and retries ─────────────────────────

class Http:
    def __init__(self, cache_path, use_cache=True):
        self.cache_path = Path(cache_path)
        self.use_cache = use_cache
        self.cache = self._load() if use_cache else {}
        self.dirty = 0
        self.deadline = None
        self._last = 0.0
        self.requests = 0
        self.cache_hits = 0

    def _load(self):
        try:
            data = json.loads(self.cache_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        now = time.time()
        return {k: v for k, v in data.items() if isinstance(v, dict) and now - v.get('t', 0) < CACHE_TTL}

    def save(self):
        if not self.use_cache or not self.dirty:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.cache), encoding='utf-8')
            os.replace(tmp, self.cache_path)
            self.dirty = 0
        except OSError as e:
            warn(f"Couldn't save cache to {self.cache_path}: {e}")
            self.use_cache = False

    def get_json(self, url, params=None, body=None):
        if params:
            url += '?' + urllib.parse.urlencode(params, doseq=True)
        key = hashlib.sha1((url + '\n' + (json.dumps(body, sort_keys=True) if body else '')).encode()).hexdigest()
        hit = self.cache.get(key)
        if hit is not None:
            self.cache_hits += 1
            return hit['d']
        data = self._fetch(url, body)
        if self.use_cache:
            self.cache[key] = {'t': time.time(), 'd': data}
            self.dirty += 1
            if self.dirty >= 25:
                self.save()
        return data

    def _fetch(self, url, body):
        host = urllib.parse.urlsplit(url).netloc
        for attempt in range(RETRIES):
            if self.deadline and time.monotonic() >= self.deadline:
                raise BudgetExceeded()
            wait = MIN_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            timeout = REQUEST_TIMEOUT
            if self.deadline:
                timeout = max(1.0, min(timeout, self.deadline - time.monotonic()))
            headers = {'Accept': 'application/json', 'User-Agent': f'resolve_csv/{__version__}'}
            data = None
            if body is not None:
                data = json.dumps(body).encode('utf-8')
                headers['Content-Type'] = 'application/json'
            req = urllib.request.Request(url, data=data, headers=headers)
            self._last = time.monotonic()
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode('utf-8'))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return {}
                if e.code in (429, 500, 502, 503, 504) and attempt < RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"HTTP {e.code} from {host}")
            except (urllib.error.URLError, OSError) as e:
                reason = getattr(e, 'reason', e)
                if 'CERTIFICATE_VERIFY_FAILED' in str(reason):
                    raise RuntimeError(f"SSL certificate check failed for {host} (see Troubleshooting)")
                if attempt < RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"network error reaching {host}: {reason}")
            except ValueError:
                raise RuntimeError(f"unreadable response from {host}")
        raise RuntimeError(f"no response from {host}")


# ── Term collection ─────────────────────────────────────────────────

class Terms:
    """Everything found for one input value."""

    def __init__(self, value):
        self.input = value
        self.items = []
        self._seen = set()
        self.errors = []
        self.truncated = False
        self.add(value, 'input')

    def add(self, name, kind, ontology='', term_id='', iri='', parent=''):
        name = str(name or '').strip()
        if not name:
            return
        key = (name.lower(), kind, ontology, term_id)
        if key in self._seen:
            return
        self._seen.add(key)
        self.items.append({'name': name, 'kind': kind, 'ontology': ontology,
                           'term_id': term_id, 'iri': iri, 'parent': parent})

    def of(self, kind):
        return [t for t in self.items if t['kind'] == kind]

    @property
    def matched(self):
        return bool(self.of('label'))


def _label(term):
    label = term.get('label') or ''
    if isinstance(label, list):
        label = label[0] if label else ''
    return str(label).strip()


def _synonyms(term):
    syns = term.get('synonyms')
    if syns is None:
        syns = term.get('synonym')
    if not syns:
        return []
    if isinstance(syns, str):
        syns = [syns]
    out = []
    for s in syns:
        if isinstance(s, dict):
            s = s.get('value') or s.get('label') or ''
        s = str(s).strip()
        if s:
            out.append(s)
    return out


def _term_id(term):
    if term.get('obo_id'):
        return term['obo_id']
    sf = term.get('short_form') or ''
    return sf.replace('_', ':', 1) if '_' in sf else sf


# ── Drugs and phenotypes (OLS4) ─────────────────────────────────────

def _walk_children(http, terms, onto, iri, parent_label, depth, level, visited):
    if level > depth:
        return
    encoded = urllib.parse.quote(urllib.parse.quote(iri, safe=''), safe='')  # OLS4 needs double encoding
    try:
        data = http.get_json(f"{OLS_BASE}/ontologies/{onto}/terms/{encoded}/children", {'size': MAX_CHILDREN})
    except RuntimeError as e:
        terms.errors.append(f"OLS children: {e}")
        return
    for child in data.get('_embedded', {}).get('terms', []) or []:
        c_iri = child.get('iri')
        if not c_iri or c_iri in visited:
            continue
        visited.add(c_iri)
        label, tid = _label(child), _term_id(child)
        terms.add(label, 'child', onto, tid, c_iri, parent_label)
        for s in _synonyms(child):
            terms.add(s, 'child_synonym', onto, tid, c_iri, label)
        if level < depth:
            _walk_children(http, terms, onto, c_iri, label, depth, level + 1, visited)


def resolve_ontology(http, category, value, children=True, oxo=False):
    terms = Terms(value)
    ontologies = ONTOLOGIES.get(category, [])
    if not ontologies:
        terms.errors.append(f"no ontologies configured for '{category}'")
        return terms
    try:
        try:
            data = http.get_json(f"{OLS_BASE}/search", {
                'q': value,
                'ontology': ','.join(ontologies),
                'rows': MAX_SEARCH_HITS,
                'exact': 'false',
                'queryFields': 'label,synonym',
                'fieldList': 'label,synonym,iri,ontology_name,short_form,obo_id',
            })
            hits = data.get('response', {}).get('docs', []) or []
        except RuntimeError as e:
            terms.errors.append(f"OLS search: {e}")
            hits = []

        ids = set()
        for hit in hits:
            label, tid = _label(hit), _term_id(hit)
            onto = (hit.get('ontology_name') or '').lower()
            iri = hit.get('iri') or ''
            terms.add(label, 'label', onto, tid, iri)
            for s in _synonyms(hit):
                terms.add(s, 'synonym', onto, tid, iri, label)
            if tid:
                ids.add(tid)
            depth = EXPAND_CHILDREN.get(onto, 0) if children else 0
            if depth and iri:
                _walk_children(http, terms, onto, iri, label, depth, 1, {iri})

        targets = OXO_TARGETS.get(category) if oxo else None
        if targets and ids:
            try:
                data = http.get_json(f"{OXO_BASE}/search", body={
                    'ids': sorted(ids), 'mappingTarget': targets, 'distance': OXO_DISTANCE})
                for r in data.get('_embedded', {}).get('searchResults', []) or []:
                    source = r.get('curie') or r.get('queryId') or ''
                    for m in r.get('mappingResponseList', []) or []:
                        terms.add(m.get('label'), 'oxo', m.get('targetPrefix') or '',
                                  m.get('curie') or '', '', source)
            except RuntimeError as e:
                terms.errors.append(f"OxO: {e}")
    except BudgetExceeded:
        terms.truncated = True
    return terms


def resolve_value(http, category, value, opts):
    http.deadline = time.monotonic() + TERM_BUDGET if TERM_BUDGET else None
    try:
        return resolve_ontology(http, category, value, children=not opts.no_children, oxo=opts.oxo)
    finally:
        http.deadline = None


# ── CSV reading and column detection ────────────────────────────────

def read_csv(path):
    try:
        with open(path, newline='', encoding='utf-8-sig') as fh:
            sample = fh.read(64 * 1024)
            fh.seek(0)
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=',;\t|').delimiter
            except csv.Error:
                delimiter = '\t' if path.suffix.lower() == '.tsv' else ','
            reader = csv.DictReader(fh, delimiter=delimiter)
            if not reader.fieldnames:
                raise UserError(f"{path.name} is empty or has no header row.")
            rows = [r for r in reader
                    if any((v or '').strip() for v in r.values() if isinstance(v, str))]
            fieldnames = [f for f in reader.fieldnames if f is not None]
    except UnicodeDecodeError:
        raise UserError(f"{path.name} isn't UTF-8 text. In Excel, use Save As > 'CSV UTF-8'.")
    except PermissionError:
        raise UserError(f"You don't have permission to read {path.name}.")
    except OSError as e:
        raise UserError(f"Couldn't read {path.name}: {e.strerror or e}")
    except csv.Error as e:
        raise UserError(f"Couldn't parse {path.name}: {e}")
    if not rows:
        raise UserError(f"{path.name} has a header but no data rows.")
    return rows, fieldnames, delimiter


def detect_columns(fieldnames):
    mapping = []
    for col in fieldnames:
        low = (col or '').lower()
        for cat, words in AUTO_KEYWORDS:
            if any(w in low for w in words):
                mapping.append((col, cat))
                break
    return mapping


def sample_value(rows, column, width=30):
    for r in rows:
        v = (r.get(column) or '').strip()
        if v:
            return v if len(v) <= width else v[:width - 1] + '...'
    return ''


def split_parts(value, sep):
    value = (value or '').strip()
    if not value:
        return []
    if not sep:
        return [value]
    return [p.strip() for p in value.split(sep) if p.strip()]


def suggest_separator(rows, mapping):
    counts = Counter()
    for r in rows[:500]:
        for col, _ in mapping:
            v = r.get(col) or ''
            for s in (';', '|'):
                if s in v:
                    counts[s] += 1
    return counts.most_common(1)[0][0] if counts else ''


# ── Organising results ──────────────────────────────────────────────
#
# Each value is organised the way the AGMP search page shows it:
#   best match     the OLS hit that fits the input best (exact > synonym > top hit)
#   related terms  the other hits, e.g. warfarin sodium, (R)-warfarin
#   child terms    narrower terms below the matches (EFO/MONDO/ChEBI children)
#   synonyms       other names for the best match
#   all names      everything above, de-duplicated: use it to search other data

RELATIONS = {'synonym': 'synonym', 'child': 'child term', 'child_synonym': 'child term synonym',
             'oxo': 'cross-ontology mapping'}
MATCH_TYPES = ['exact', 'synonym', 'fuzzy', 'no_match', 'error', 'empty']
TYPE_PLURAL = {'drug': 'drugs', 'phenotype': 'phenotypes'}


def join_unique(items, sep='; '):
    """De-duplicate (case-insensitive), keep order, join."""
    out, seen = [], set()
    for item in items:
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return sep.join(out)


def tag(name, term_id):
    return f"{name} [{term_id}]" if term_id else name


def best_match(terms):
    """Return (best hit or None, match type) for one value."""
    labels = terms.of('label')
    if not labels:
        return None, ('error' if terms.errors else 'no_match')
    q = terms.input.strip().lower()
    for t in labels:
        if t['name'].lower() == q:
            return t, 'exact'
    for s in terms.of('synonym'):
        if s['name'].lower() == q:
            for t in labels:
                if t['term_id'] == s['term_id'] and t['ontology'] == s['ontology']:
                    return t, 'synonym'
    return labels[0], 'fuzzy'


def describe(terms):
    """Organise one value's results into best match / related / children / synonyms."""
    best, match = best_match(terms)
    if terms.errors or terms.truncated:
        if best:
            match += ' (incomplete)'
    related = [t for t in terms.of('label') if t is not best]
    synonyms = [t for t in terms.of('synonym')
                if best and t['term_id'] == best['term_id'] and t['ontology'] == best['ontology']]
    return {
        'input': terms.input,
        'match': match,
        'best': best,
        'related': related,
        'children': terms.of('child'),
        'synonyms': synonyms,
        'oxo': terms.of('oxo'),
        'all_names': [t['name'] for t in terms.items],
    }


def match_word(match):
    return match.split(' ')[0]


# ── Writing ─────────────────────────────────────────────────────────

def wide_fields(oxo):
    return (['match', 'best_match', 'best_match_id', 'related_terms', 'child_terms', 'synonyms']
            + (['oxo'] if oxo else []) + ['all_names'])


def list_fields(oxo):
    return (['input', 'rows', 'match', 'best_match', 'best_match_id', 'ontology', 'best_match_iri',
             'related_terms', 'child_terms', 'synonyms'] + (['oxo'] if oxo else [])
            + ['all_names', 'name_count'])


TERMS_FIELDS = ['category', 'input', 'match', 'relation', 'name', 'term_id', 'ontology', 'iri', 'parent']


def wide_values(described, oxo):
    """Values for one cell (one or more values split from it). Names only, for readability."""
    bests = [d['best'] for d in described if d['best']]
    out = {
        'match': '; '.join(d['match'] for d in described) if described else 'empty',
        'best_match': join_unique(b['name'] for b in bests),
        'best_match_id': join_unique(b['term_id'] for b in bests),
        'related_terms': join_unique(t['name'] for d in described for t in d['related']),
        'child_terms': join_unique(t['name'] for d in described for t in d['children']),
        'synonyms': join_unique(t['name'] for d in described for t in d['synonyms']),
        'all_names': join_unique(n for d in described for n in d['all_names']),
    }
    if oxo:
        out['oxo'] = join_unique(tag(t['name'], t['term_id']) for d in described for t in d['oxo'])
    return out


def write_resolved(path, rows, fieldnames, mapping, described, sep, oxo):
    """Your rows, unchanged, plus resolved columns after each drug/phenotype column."""
    extra = {col: [f"{col}_{f}" for f in wide_fields(oxo)] for col, _ in mapping}
    clash = sorted({c for cols in extra.values() for c in cols} & set(fieldnames))
    if clash:
        raise UserError(f"The input already has columns named {', '.join(clash[:5])}. "
                        "Run on the original file, not a resolved one.")
    columns = []
    for f in fieldnames:  # resolved columns sit right after the column they resolve
        columns.append(f)
        columns.extend(extra.get(f, []))
    with open(path, 'w', newline='', encoding='utf-8-sig') as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            out = dict(row)
            for col, cat in mapping:
                parts = split_parts(row.get(col), sep)
                vals = wide_values([described[(cat, p.lower())] for p in parts], oxo)
                for f in wide_fields(oxo):
                    out[f"{col}_{f}"] = vals[f]
            writer.writerow(out)
    return sum(len(v) for v in extra.values())


def write_list(path, category, described, row_counts, oxo):
    """One row per unique value of one type: the resolved drug (or phenotype) list."""
    items = sorted(((k, d) for k, d in described.items() if k[0] == category),
                   key=lambda kd: kd[1]['input'].lower())
    with open(path, 'w', newline='', encoding='utf-8-sig') as fh:
        writer = csv.DictWriter(fh, fieldnames=list_fields(oxo), extrasaction='ignore')
        writer.writeheader()
        for key, d in items:
            best = d['best'] or {}
            names = join_unique(d['all_names'])
            writer.writerow({
                'input': d['input'],
                'rows': row_counts.get(key, 0),
                'match': d['match'],
                'best_match': best.get('name', ''),
                'best_match_id': best.get('term_id', ''),
                'ontology': best.get('ontology', ''),
                'best_match_iri': best.get('iri', ''),
                'related_terms': join_unique(tag(t['name'], t['term_id']) for t in d['related']),
                'child_terms': join_unique(tag(t['name'], t['term_id']) for t in d['children']),
                'synonyms': join_unique(t['name'] for t in d['synonyms']),
                'oxo': join_unique(tag(t['name'], t['term_id']) for t in d['oxo']),
                'all_names': names,
                'name_count': len(names.split('; ')) if names else 0,
            })
    return len(items)


def write_terms(path, results, described):
    """One row per resolved name: easiest to filter, pivot or join."""
    n = 0
    with open(path, 'w', newline='', encoding='utf-8-sig') as fh:
        writer = csv.DictWriter(fh, fieldnames=TERMS_FIELDS)
        writer.writeheader()
        for key, terms in results.items():
            d = described[key]
            ordered = ([d['best']] if d['best'] else []) + [t for t in terms.items
                                                            if t is not d['best'] and t['kind'] != 'input']
            for t in ordered:
                if t is d['best']:
                    relation = 'best match'
                elif t['kind'] == 'label':
                    relation = 'related term'
                else:
                    relation = RELATIONS.get(t['kind'], t['kind'])
                writer.writerow({'category': key[0], 'input': terms.input, 'match': d['match'],
                                 'relation': relation, 'name': t['name'], 'term_id': t['term_id'],
                                 'ontology': t['ontology'], 'iri': t['iri'], 'parent': t['parent']})
                n += 1
    return n


# ── Interactive steps ───────────────────────────────────────────────

def rel(path):
    """Show a path relative to the current folder when that's shorter."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def list_inputs():
    if not INPUT_DIR.is_dir():
        return []
    return sorted((p for p in INPUT_DIR.iterdir()
                   if p.is_file() and p.suffix.lower() in CSV_SUFFIXES and not p.name.startswith('.')),
                  key=lambda p: p.name.lower())


def find_input(raw):
    """A file in the input folder, or a path. '1_drugs' finds '1_drugs.csv'."""
    p = clean_path(raw)
    if not str(p) or str(p) == '.':
        return None
    candidates = [p] if p.is_absolute() else [INPUT_DIR / p, p]
    if not p.suffix:
        candidates += [c.with_name(c.name + ext) for c in list(candidates) for ext in ('.csv', '.tsv', '.txt')]
    return next((c for c in candidates if c.is_file()), None)


def step_file(given):
    """Find the input file, or explain clearly why it can't be used."""
    path = find_input(given)
    if not path:
        raw = clean_path(given)
        folder = next((c for c in ([raw] if raw.is_absolute() else [INPUT_DIR / raw, raw]) if c.is_dir()), None)
        if folder:
            raise UserError(f"'{given}' is a folder, not a file. Give the name of a CSV file inside it.")
        files = list_inputs()
        if raw.parent == Path('.'):
            where = f"  Looked in: {rel(INPUT_DIR)}/ and the current folder"
        elif raw.is_absolute():
            where = f"  Looked for: {raw}"
        else:
            where = f"  Looked for: {rel(INPUT_DIR / raw)} and {raw}"
        lines = [f"File not found: {given}", where]
        if raw.parent == Path('.'):  # suggest only for bare names, not paths
            typed = raw.name.lower()
            stem = Path(typed).stem
            names = {f.name.lower(): f.name for f in files}
            starts = [n for n in names if n.startswith(stem)]
            close = difflib.get_close_matches(typed, list(names), n=3, cutoff=0.8)
            close += difflib.get_close_matches(stem, [Path(n).stem for n in names], n=3, cutoff=0.8)
            close = [n if n in names else next(k for k in names if Path(k).stem == n) for n in close]
            suggest = list(dict.fromkeys(starts + close))[:3]
            if suggest:
                lines.append(f"  Did you mean: {', '.join(names[n] for n in suggest)}?")
        if files:
            shown = ', '.join(f.name for f in files[:15]) + (f" (+{len(files) - 15} more)" if len(files) > 15 else '')
            lines.append(f"  Files in {rel(INPUT_DIR)}/: {shown}")
        else:
            lines.append(f"  {rel(INPUT_DIR)}/ has no CSV files. Copy your CSV there first.")
        raise UserError('\n'.join(lines))

    if path.suffix.lower() in SPREADSHEET_SUFFIXES:
        raise UserError(f"{path.name} is a spreadsheet, not a CSV. Open it in Excel and use "
                        f"File > Save As > 'CSV UTF-8', put the .csv in {rel(INPUT_DIR)}/, and run again.")
    try:
        with open(path, 'rb') as fh:
            head = fh.read(8192)
    except PermissionError:
        raise UserError(f"You don't have permission to read {rel(path)}.")
    except OSError as e:
        raise UserError(f"Couldn't open {rel(path)}: {e.strerror or e}")
    if b'\x00' in head:
        raise UserError(f"{path.name} doesn't look like a text CSV file (it contains binary data).")
    if path.suffix.lower() not in CSV_SUFFIXES:
        warn(f"{path.name} doesn't end in .csv; reading it as CSV anyway.")
    return path


def usage_with_files():
    """Printed when no file name is given."""
    say("Usage: python3 resolve_csv.py FILE [options]")
    say(f"FILE is a CSV in {rel(INPUT_DIR)}/ (or a path). For all options: python3 resolve_csv.py --help")
    files = list_inputs()
    say()
    if files:
        info(f"Files in {rel(INPUT_DIR)}/:")
        for f in files:
            say(f"  {f.name}")
        say()
        say(f"Example: python3 resolve_csv.py {files[0].name}")
    else:
        if not INPUT_DIR.is_dir():
            INPUT_DIR.mkdir(parents=True, exist_ok=True)
            warn(f"Created {rel(INPUT_DIR)}/.")
        warn(f"No CSV files in {rel(INPUT_DIR)}/ yet. Copy your CSV there, then run the command above.")


def show_columns(path, rows, fieldnames, delimiter):
    kind = {',': 'comma', ';': 'semicolon', '\t': 'tab', '|': 'pipe'}.get(delimiter, repr(delimiter))
    say()
    heading(f"{path.name}: {len(rows)} rows, {len(fieldnames)} columns ({kind}-separated)")
    width = max(len(f) for f in fieldnames)
    for i, f in enumerate(fieldnames, 1):
        say(f"  {i:>2}) {f:<{width}}   e.g. {sample_value(rows, f) or '(empty)'}")


def parse_column_specs(specs, fieldnames):
    mapping = []
    for spec in specs:
        if '=' not in spec:
            raise UserError(f"Bad --column '{spec}'. Use COLUMN=TYPE, e.g. 'Drug=drug'.")
        col, cat = (x.strip() for x in spec.rsplit('=', 1))
        cat = cat.lower()
        if col not in fieldnames:
            raise UserError(f"Column '{col}' isn't in the file. Columns: {', '.join(fieldnames)}")
        if cat not in CATEGORIES:
            raise UserError(f"Type '{cat}' must be one of: {', '.join(CATEGORIES)}")
        mapping.append((col, cat))
    return mapping


def step_columns(ui, rows, fieldnames):
    mapping = detect_columns(fieldnames)
    if mapping:
        say()
        heading("Detected:")
        for col, cat in mapping:
            say(f"  {col}  {ARROW}  {cat}")
        if ui.confirm("Use these columns?", True):
            return mapping
    elif not ui.interactive:
        raise UserError("No drug/phenotype columns detected from the headers. "
                        "Pass --column 'COLUMN=drug' (or phenotype), or run without -y.")
    else:
        say()
        warn("No drug/phenotype columns detected from the headers.")

    keys = {'d': 'drug', 'p': 'phenotype', 's': None}
    while True:
        say("\nFor each column type [d]rug, [p]henotype or [s]kip (skipped columns are copied as-is).")
        detected = dict(mapping)
        mapping = []
        for col in fieldnames:
            default = {'drug': 'd', 'phenotype': 'p'}.get(detected.get(col), 's')
            while True:
                key = ui.ask(f"  {col} (e.g. {sample_value(rows, col) or 'empty'})", default).lower()[:1]
                if key in keys:
                    break
                warn("    Type d, p or s.")
            if keys[key]:
                mapping.append((col, keys[key]))
        if mapping:
            return mapping
        error("Pick at least one column to resolve.")


def step_split(ui, rows, mapping, given):
    if given is not None:
        return given
    sep = suggest_separator(rows, mapping)
    if not sep:
        return ''
    name = {';': 'semicolons', '|': 'pipes'}[sep]
    say()
    return sep if ui.confirm(f"Some cells hold several values separated by {name} ('{sep}'). Split them?",
                             True) else ''


def output_prefix(raw, in_path):
    """Turn -o into a prefix: plain names go in the output folder; strip .csv and _resolved."""
    p = clean_path(raw)
    if not p.is_absolute() and p.parent == Path('.'):
        p = OUTPUT_DIR / p
    if p.suffix.lower() == '.csv':
        p = p.with_suffix('')
    if p.name.endswith('_resolved'):
        p = p.with_name(p.name[:-len('_resolved')])
    return p


def planned_files(prefix, categories, want_terms):
    files = [('resolved', prefix.with_name(prefix.name + '_resolved.csv'))]
    for cat in CATEGORIES:
        if cat in categories:
            files.append((cat, prefix.with_name(f"{prefix.name}_{TYPE_PLURAL[cat]}.csv")))
    if want_terms:
        files.append(('terms', prefix.with_name(prefix.name + '_terms.csv')))
    return files


def timestamp():
    """Local date and time for output names, e.g. 20261008_214312 (sorts in time order)."""
    return datetime.now().strftime('%Y%m%d_%H%M%S')


def step_output(ui, in_path, given_prefix, want_terms, categories):
    if not want_terms and ui.interactive:
        say()
        want_terms = ui.confirm("Also write a terms file with one row per resolved name?", False)

    if given_prefix:
        prefix = output_prefix(given_prefix, in_path)
        files = planned_files(prefix, categories, want_terms)
    else:
        base, n = f"{in_path.stem}_{timestamp()}", 1
        while True:  # two runs in the same second get _2, _3, ...
            prefix = OUTPUT_DIR / (base if n == 1 else f"{base}_{n}")
            files = planned_files(prefix, categories, want_terms)
            if not any(p.exists() for _, p in files):
                break
            n += 1

    if any(p.resolve() == in_path.resolve() for _, p in files):
        raise UserError("That output name would overwrite the input file. Choose another with -o.")
    try:
        prefix.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UserError(f"Couldn't create the output folder {prefix.parent}: {e}")
    existing = [p.name for _, p in files if p.exists()]
    if existing and not ui.confirm(f"{', '.join(existing)} already exist. Overwrite?", not ui.interactive):
        raise UserError("Not overwriting. Choose another name with -o, or run again.")

    say()
    info(f"Output files, in {rel(prefix.parent)}/:")
    for kind, path in files:
        say(f"  {path.name}")
    return files


def make_progress():
    tty = sys.stdout.isatty()
    cols = shutil.get_terminal_size((100, 20)).columns

    def progress(i, total, cat, value, terms):
        mark = MARK_OK if terms.matched else (MARK_ERR if terms.errors else MARK_NONE)
        if tty:
            done = int(20 * i / total)
            line = f"\r[{'#' * done}{'-' * (20 - done)}] {i:>{len(str(total))}}/{total}  {mark} {cat}: {value}"
            sys.stdout.write(line[:cols - 1].ljust(cols - 1))
            if i == total:
                sys.stdout.write('\n')
            sys.stdout.flush()
        else:
            say(f"[{i}/{total}] {mark} {cat}: {value}")
    return progress


def print_summary(described, elapsed, http):
    counts = {}
    for (cat, _), d in described.items():
        counts.setdefault(cat, Counter())[match_word(d['match'])] += 1
    say()
    heading(f"Done in {elapsed:.1f}s  ({http.requests} requests, {http.cache_hits} from cache)")
    say(f"  {'Type':<10} {'Unique':>6} {'Exact':>6} {'Synonym':>8} {'Fuzzy':>6} {'No match':>9} {'Errors':>7}")
    for cat in CATEGORIES:
        c = counts.get(cat)
        if c:
            say(f"  {cat:<10} {sum(c.values()):>6} {c['exact']:>6} {c['synonym']:>8} {c['fuzzy']:>6} "
                f"{c['no_match']:>9} {c['error']:>7}")

    fuzzy = [d for d in described.values() if match_word(d['match']) == 'fuzzy']
    if fuzzy:
        say()
        noun = 'this fuzzy match' if len(fuzzy) == 1 else f'these {len(fuzzy)} fuzzy matches'
        warn(f"Check {noun} (the input wasn't an exact name or synonym):")
        for d in fuzzy[:10]:
            say(f"  {d['input']}  {ARROW}  {tag(d['best']['name'], d['best']['term_id'])}")
        if len(fuzzy) > 10:
            say(f"  ... and {len(fuzzy) - 10} more (filter the match column for 'fuzzy')")
    missed = [d['input'] for d in described.values() if not d['best']]
    if missed:
        warn(f"Not matched: {', '.join(missed[:10])}" + (f" and {len(missed) - 10} more" if len(missed) > 10 else ''))
    errs = [d for d in described.values() if match_word(d['match']) == 'error' or '(incomplete)' in d['match']]
    if errs:
        warn("Some lookups failed or were cut short. Re-run later; successful lookups are cached.")


# ── Main ────────────────────────────────────────────────────────────

def parse_args(argv):
    p = argparse.ArgumentParser(
        prog='resolve_csv.py',
        description="Resolve drugs and phenotypes (EBI OLS4) in a CSV and write resolved CSVs.",
        epilog="Example: python3 resolve_csv.py samples.csv -y -c 'Rx=drug' --terms")
    p.add_argument('input', nargs='?',
                   help="input CSV: a file name in the input folder (e.g. 1_drugs.csv) or a path")
    p.add_argument('-o', '--output', metavar='NAME',
                   help="fixed output name instead of the date-time stamp: writes NAME_resolved.csv, "
                        "NAME_drugs.csv, ... in the output folder (default: <input>_<YYYYMMDD_HHMMSS>)")
    p.add_argument('-y', '--yes', action='store_true', help="don't ask questions; use detected columns and defaults")
    p.add_argument('-c', '--column', action='append', default=[], metavar='COLUMN=TYPE',
                   help="column to resolve and its type: drug or phenotype (repeatable)")
    p.add_argument('-s', '--split', default=None, metavar='SEP',
                   help="separator for cells with several values, e.g. ';' (default: ask/detect)")
    p.add_argument('-t', '--terms', action='store_true', help="also write NAME_terms.csv, one row per resolved name")
    p.add_argument('--no-children', action='store_true', help="don't collect child terms (faster)")
    p.add_argument('--oxo', action='store_true', help="also fetch cross-ontology mappings for phenotypes (EBI OxO)")
    p.add_argument('--input-dir', metavar='DIR', help=f"folder to read input CSVs from (default: {INPUT_DIR.name}/ next to the script)")
    p.add_argument('--output-dir', metavar='DIR', help=f"folder to write results to (default: {OUTPUT_DIR.name}/ next to the script)")
    p.add_argument('--no-cache', action='store_true', help="don't read or write the lookup cache")
    p.add_argument('--cache-file', default=str(CACHE_FILE), help=f"cache location (default: {CACHE_FILE})")
    p.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    return p.parse_args(argv)


FILE_NOTES = {
    'resolved': 'your rows + resolved columns',
    'drug': 'one row per unique drug',
    'phenotype': 'one row per unique phenotype',
    'terms': 'one row per resolved name',
}


def run(args, ui, http):
    heading(f"resolve_csv {__version__} - drugs and phenotypes")
    in_path = step_file(args.input)
    rows, fieldnames, delimiter = read_csv(in_path)
    show_columns(in_path, rows, fieldnames, delimiter)

    mapping = parse_column_specs(args.column, fieldnames) if args.column else step_columns(ui, rows, fieldnames)
    sep = step_split(ui, rows, mapping, args.split)
    files = step_output(ui, in_path, args.output, args.terms, {cat for _, cat in mapping})

    todo, row_counts = {}, Counter()
    for row in rows:
        in_row = set()
        for col, cat in mapping:
            for part in split_parts(row.get(col), sep):
                key = (cat, part.lower())
                todo.setdefault(key, part)
                in_row.add(key)
        row_counts.update(in_row)
    if not todo:
        raise UserError("The chosen columns are empty; nothing to resolve.")

    per_cat = Counter(cat for cat, _ in todo)
    breakdown = ', '.join(f"{n} {TYPE_PLURAL[cat] if n != 1 else cat}" for cat, n in sorted(per_cat.items()))
    say(f"\n{len(todo)} unique values to resolve ({breakdown}).")
    if not ui.confirm("Start?", True):
        say("Nothing written.")
        return 0

    progress = make_progress()
    results = {}
    started = time.monotonic()
    for i, (key, value) in enumerate(todo.items(), 1):
        results[key] = resolve_value(http, key[0], value, args)
        progress(i, len(todo), key[0], value, results[key])
    elapsed = time.monotonic() - started
    http.save()

    described = {k: describe(t) for k, t in results.items()}
    written = []
    try:
        for kind, path in files:
            if kind == 'resolved':
                n = write_resolved(path, rows, fieldnames, mapping, described, sep, args.oxo)
                written.append((path, f"{FILE_NOTES[kind]} ({len(rows)} rows, {n} new columns)"))
            elif kind == 'terms':
                n = write_terms(path, results, described)
                written.append((path, f"{FILE_NOTES[kind]} ({n} rows)"))
            else:
                n = write_list(path, kind, described, row_counts, args.oxo)
                written.append((path, f"{FILE_NOTES[kind]} ({n} rows)"))
    except OSError as e:
        raise UserError(f"Couldn't write the output: {e}. Is a file open in Excel?")

    print_summary(described, elapsed, http)
    say()
    width = max(len(rel(p)) for p, _ in written)
    for path, note in written:
        success(f"Wrote {rel(path):<{width}}  {note}")
    return 0


def main(argv=None):
    global INPUT_DIR, OUTPUT_DIR
    args = parse_args(argv)
    if args.input_dir:
        INPUT_DIR = clean_path(args.input_dir).resolve()
    if args.output_dir:
        OUTPUT_DIR = clean_path(args.output_dir).resolve()
    if not args.input:
        usage_with_files()
        return 2
    interactive = sys.stdin.isatty() and not args.yes
    ui = Prompter(interactive)
    http = Http(args.cache_file, use_cache=not args.no_cache)
    try:
        return run(args, ui, http)
    except KeyboardInterrupt:
        say()
        warn("Cancelled. Nothing written.")
        return 130
    except UserError as e:
        error(f"Error: {e}")
        return 1
    finally:
        http.save()


if __name__ == '__main__':
    sys.exit(main())