#!/usr/bin/env python3
"""Batch LightOnOCR transcription over the rendered sample pages.

Reads pages_manifest.csv, calls the IONOS hub (lightonai/LightOnOCR-2-1B)
once per page, appends one JSON line per call to
<workdir>/results/ocr_transcriptions.jsonl (checkpoint: re-runs skip keys
already present with status ok). Retries 3x on non-200/timeout with
backoff. Never prints credentials.

Usage: python3 run_ocr.py --workdir DIR
"""
import argparse
import base64
import csv
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

MODEL = "lightonai/LightOnOCR-2-1B"
BASE = None  # resolved in main
HEADERS = None

PROMPT = (
    "Transcribe this document page faithfully and completely. Preserve "
    "headings, bold markers, tables (as markdown), and form-field labels "
    "verbatim. Bracket non-text page elements as [Stempel], [Unterschrift], "
    "[Handschrift], [QR-Code], [Logo]. Output only the transcription."
)


def call_page(png_path: Path, max_tokens: int = 4096) -> tuple[str, dict]:
    data_url = ("data:image/png;base64,"
                + base64.b64encode(png_path.read_bytes()).decode())
    payload = {
        "model": MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }],
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    last_err = None
    for attempt in range(3):
        try:
            r = requests.post(f"{BASE}/chat/completions", headers=HEADERS,
                              json=payload, timeout=240)
            if r.ok:
                d = r.json()
                text = d["choices"][0]["message"]["content"]
                return "ok", {"text": text, "usage": d.get("usage", {}),
                              "http": r.status_code}
            last_err = f"http {r.status_code}: {r.text[:200]}"
        except requests.RequestException as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep((4, 16, 64)[min(attempt, 2)])
    return "fail", {"error": last_err}


def main() -> int:
    global BASE, HEADERS
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    work = Path(args.workdir).expanduser()
    results = work / "results"
    results.mkdir(parents=True, exist_ok=True)
    out_path = results / "ocr_transcriptions.jsonl"

    BASE = private.IO_EMB_URL.rsplit("/embeddings", 1)[0]
    HEADERS = {"Authorization": f"Bearer {private.IO_EMB_KEY}",
               "Content-Type": "application/json"}

    done: set[str] = set()
    if out_path.exists():
        with out_path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("status") == "ok":
                    done.add(f"{rec['oparlKey']}#p{rec['page']}")

    with (work / "pages_manifest.csv").open(newline="", encoding="utf-8") as fh:
        pages = list(csv.DictReader(fh))
    todo = [r for r in pages if f"{r['oparlKey']}#p{r['page']}" not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"pages: {len(pages)} total, {len(done)} already done, "
          f"{len(todo)} to run", flush=True)

    counts = {"ok": 0, "fail": 0}
    started = time.time()
    with out_path.open("a", encoding="utf-8") as out:
        for i, r in enumerate(todo):
            t0 = time.time()
            status, extra = call_page(Path(r["png"]))
            rec = {"oparlKey": r["oparlKey"], "class": r["class"],
                   "page": r["page"], "status": status,
                   "seconds": round(time.time() - t0, 1),
                   "model": MODEL, **extra}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            counts[status] += 1
            if (i + 1) % 10 == 0 or i + 1 == len(todo):
                elapsed = time.time() - started
                print(f"[{i + 1}/{len(todo)}] ok={counts['ok']} "
                      f"fail={counts['fail']} elapsed={elapsed / 60:.1f}min",
                      flush=True)
            if status != "fail":
                time.sleep(1.2)
    print(f"done: {counts}", flush=True)
    return 1 if counts["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
