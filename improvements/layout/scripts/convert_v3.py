#!/usr/bin/env python3
"""Merge the 4 LightOnOCR-3 grounding job chunks into a v3 workdir that
the existing eval scripts (extract_features / classify / analyze /
compare_runs) can consume unchanged.

Output:
  v3/manifest.csv            union(r1, r2 manifests, dedup by oparlKey)
  v3/results/ocr_transcriptions.jsonl   one line per PAGE in eval format
"""
import csv
import json
from pathlib import Path

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
V3 = BASE / "v3"
RES = V3 / "results"
RES.mkdir(parents=True, exist_ok=True)

# --- union manifest -------------------------------------------------------
rows, seen = [], set()
for base in (BASE, BASE / "r2"):
    p = base / "manifest.csv"
    for r in csv.DictReader(open(p, encoding="utf-8")):
        if r["oparlKey"] not in seen:
            seen.add(r["oparlKey"])
            rows.append(r)
with open(V3 / "manifest.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
key2cls = {r["oparlKey"]: r["class"] for r in rows}

# --- merge grounding chunks ----------------------------------------------
n_pages, n_missing_cls = 0, 0
with open(RES / "ocr_transcriptions.jsonl", "w", encoding="utf-8") as out:
    for chunk in "abcd":
        p = BASE / f"results_v3_{chunk}.jsonl"
        if not p.is_file():
            continue
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            r = json.loads(line)
            token = r["key"]                       # e.g. '611890_p1'
            oparl_key, _, page = token.rpartition("_p")
            cls = key2cls.get(oparl_key, "UNKNOWN")
            if cls == "UNKNOWN":
                n_missing_cls += 1
            rec = {
                "oparlKey": oparl_key,
                "class": cls,
                "page": int(page),
                "status": "ok",
                "text": r["grounding"],
                "model": "lightonai/LightOnOCR-3-1B-grounding",
                "usage": {"completion_tokens": r.get("gen_tokens", 0)},
                "seconds": r.get("seconds", 0),
                "labels": r.get("labels", {}),
            }
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n_pages += 1

print(f"manifest docs: {len(rows)} / v3 pages merged: {n_pages} / unknown class: {n_missing_cls}")
