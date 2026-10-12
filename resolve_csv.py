#!/usr/bin/env python3
"""Resolve drug/phenotype terms against OLS4 and write one consolidated CSV."""
import argparse
import csv
import difflib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLES_DIR = os.path.join(SCRIPT_DIR, "samples")
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output")
API = "https://www.ebi.ac.uk/ols4/api/search"
ONTOLOGIES = {"drug": ("chebi",), "phenotype": ("efo", "hp", "mondo")}
OUTPUT_FIELDS = ["child_term", "canonical_match", "ontology_id", "category", "synonyms", "status"]


def clean(value):
    return "" if value is None else str(value).strip()


def key(value):
    return " ".join(clean(value).casefold().split())


def get_json(url, retries=2, timeout=15):
    last = None
    for attempt in range(retries + 1):
        try:
            request = Request(url, headers={"User-Agent": "resolve_csv.py/1.0"})
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except Exception as exc:
            last = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise last


def search(term, ontology):
    query = urlencode({"q": term, "ontology": ontology, "rows": 100})
    data = get_json(API + "?" + query)
    return data.get("response", {}).get("docs", [])


def values(doc, *names):
    result = []
    for name in names:
        value = doc.get(name, [])
        if isinstance(value, str):
            result.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    item = item.get("value") or item.get("label")
                if item:
                    result.append(str(item))
    return result


def doc_label(doc):
    label = doc.get("label", "")
    if isinstance(label, list):
        label = label[0] if label else ""
    return clean(label)


def doc_id(doc):
    value = clean(doc.get("obo_id"))
    if value:
        return value
    value = clean(doc.get("short_form"))
    return value.replace("_", ":", 1) if "_" in value else value


def resolve(term, category):
    term = clean(term)
    if not term:
        return {"child_term": "", "canonical_match": "", "ontology_id": "", "category": category, "synonyms": "", "status": "unmatched"}
    try:
        all_docs = []
        for ontology in ONTOLOGIES[category]:
            for doc in search(term, ontology):
                doc = dict(doc)
                doc["_ontology"] = ontology
                all_docs.append(doc)
            if all_docs:
                # Preserve the original category ontology priority.
                break

        q = key(term)
        selected = None
        status = "unmatched"
        for doc in all_docs:
            if key(doc_label(doc)) == q:
                selected, status = doc, "matched"
                break
        if selected is None:
            for doc in all_docs:
                if any(key(s) == q for s in values(doc, "synonym", "synonyms")):
                    selected, status = doc, "synonym"
                    break
        if selected is None:
            best_score, best_doc = 0.0, None
            for doc in all_docs:
                candidates = [doc_label(doc)] + values(doc, "synonym", "synonyms")
                score = max((difflib.SequenceMatcher(None, q, key(candidate)).ratio() for candidate in candidates if candidate), default=0.0)
                if score > best_score:
                    best_score, best_doc = score, doc
            if best_doc is not None and best_score >= 0.78:
                selected, status = best_doc, "fuzzy"

        if selected is None:
            return {"child_term": term, "canonical_match": "", "ontology_id": "", "category": category, "synonyms": "", "status": "unmatched"}
        synonyms = []
        seen = set()
        for synonym in values(selected, "synonym", "synonyms"):
            if key(synonym) not in seen and key(synonym) != key(doc_label(selected)):
                seen.add(key(synonym))
                synonyms.append(clean(synonym))
        return {"child_term": term, "canonical_match": doc_label(selected), "ontology_id": doc_id(selected), "category": category, "synonyms": " | ".join(synonyms), "status": status}
    except Exception as exc:
        return {"child_term": term, "canonical_match": "", "ontology_id": "", "category": category, "synonyms": "", "status": "unmatched"}


def read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        if not reader.fieldnames:
            raise ValueError("input has no header")
        return [clean(name) for name in reader.fieldnames], list(reader)


def detect_columns(fieldnames):
    child = next((name for name in fieldnames if name.casefold() == "child_term"), None)
    if child:
        return [(child, None)]
    detected = []
    for name in fieldnames:
        low = name.casefold()
        if "drug" in low or "medication" in low:
            detected.append((name, "drug"))
        elif any(word in low for word in ("disease", "phenotype", "condition", "trait")):
            detected.append((name, "phenotype"))
    if detected:
        return detected
    return [(fieldnames[0], None)]


def resolve_path(argument):
    if os.path.isfile(argument):
        return argument
    candidate = os.path.join(SAMPLES_DIR, os.path.basename(argument))
    if os.path.isfile(candidate):
        return candidate
    raise FileNotFoundError("input not found: " + argument)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Resolve CSV/TSV terms with OLS4")
    parser.add_argument("input")
    args, unknown = parser.parse_known_args(argv)
    if any(token == "--column" or token.startswith("--column=") for token in unknown):
        print("Note: --column is ignored; columns are auto-detected.")
    path = resolve_path(args.input)
    fieldnames, source_rows = read_csv(path)
    detected = detect_columns(fieldnames)
    if detected[0][1] is None and fieldnames[0].casefold() != "child_term":
        print("No drug/medication/phenotype header found; using first column: " + fieldnames[0])
    else:
        print("Detected columns: " + ", ".join(name for name, _ in detected))

    jobs = []
    for source_row in source_rows:
        for column, inferred_category in detected:
            term = clean(source_row.get(column))
            category = clean(source_row.get("category")) if inferred_category is None else inferred_category
            category = category.casefold()
            if category not in ONTOLOGIES:
                category = "drug" if inferred_category is None else inferred_category
            jobs.append((term, category))

    results = [None] * len(jobs)
    workers = min(16, max(1, len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(resolve, term, category): i for i, (term, category) in enumerate(jobs)}
        for future in as_completed(futures):
            results[futures[future]] = future.result()

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    stem = os.path.splitext(os.path.basename(path))[0]
    output_path = os.path.join(OUTPUT_DIR, stem + "_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_resolved.csv")
    with open(output_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(results)
    print("Wrote " + output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
