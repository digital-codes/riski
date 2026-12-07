#!/usr/bin/env python3
"""PDF bulk storage elimination analysis.
Samples live File rows deterministically, measures page counts + bytes
of the ko_pdf store, correlates with the 12-page markdown cap and chunk
coverage. Output: stdout table + results_pdf_storage.json (no secrets)."""
import csv
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

PDF_DIR = Path("/mnt_ai/data/odd26/ris/ko_pdf")
N_SAMPLE = 400


def psql(q: str):
    env = dict(os.environ)
    env["PGPASSWORD"] = private.DB_PWD
    r = subprocess.run(
        ["psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
         "-d", private.DB_NAME, "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"],
        input=q, capture_output=True, text=True, env=env, check=False)
    if r.stderr.strip():
        print("SQL ERR:", r.stderr.strip()[:300])
    return [ln.split("|") for ln in r.stdout.strip().splitlines() if ln]


rows = psql('''SELECT f."oparlKey" FROM "File" f WHERE f."deleted" IS NOT TRUE
ORDER BY md5('pdfstore' || f."oparlKey") LIMIT {0};'''.format(N_SAMPLE))
print(f"sampled live files: {len(rows)}")

page_counts = []
have_md = 0
for key in (r[0] for r in rows):
    padded = f"{int(key):08d}.pdf"
    p = PDF_DIR / padded
    if not p.is_file():
        continue
    r = subprocess.run(["pdfinfo", p], capture_output=True, text=True)
    m = [ln for ln in r.stdout.splitlines() if ln.startswith("Pages:")]
    if not m:
        continue
    pages = int(m[0].split()[1])
    md = f"{int(key):08d}.md"
    has_md = (PDF_DIR.parent / "ko_extracted" / md).is_file()
    page_counts.append({"oparlKey": key, "pages": pages,
                        "bytes": os.path.getsize(p), "has_md": int(bool(has_md))})
    have_md += int(bool(has_md))

n = len(page_counts)
over12 = [x for x in page_counts if x["pages"] > 12]
sizes = sorted(x["bytes"] for x in page_counts)
tot = sum(x["bytes"] for x in page_counts)

buckets = Counter()
for x in page_counts:
    buckets["1-2" if x["pages"] <= 2 else "3-12" if x["pages"] <= 12 else ">12"] += 1

by_bucket_bytes = {"1-2": 0, "3-12": 0, ">12": 0}
for x in page_counts:
    b = "1-2" if x["pages"] <= 2 else "3-12" if x["pages"] <= 12 else ">12"
    by_bucket_bytes[b] += x["bytes"]

out = Path("/home/agent/projects/riski/tmp/layout_eval/results_pdf_storage.json")
total_live = psql('SELECT count(*) FROM "File" f WHERE f."deleted" IS NOT TRUE;')
pdf_dir_bytes = sum(p.stat().st_size for p in PDF_DIR.glob("*.pdf"))
summary = {
    "sampled": n,
    "have_md": have_md,
    "pages_median": sizes and sorted(x["pages"] for x in page_counts)[n // 2],
    "bytes_total_sample": tot,
    "bytes_median": sizes[n // 2] if n else 0,
    "buckets_pages": dict(buckets),
    "bytes_by_bucket": by_bucket_bytes,
    "over_12p": {"count": len(over12),
                 "bytes_pct": round(100 * sum(x["bytes"] for x in over12) / tot, 1)},
    "corpus_estimate": {
        "live_files_total": int(total_live[0][0]) if total_live else None,
        "pdf_dir_bytes": pdf_dir_bytes,
    },
}
out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
print(json.dumps(summary, indent=2, ensure_ascii=False))
