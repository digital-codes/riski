#!/usr/bin/env python3
"""Stage 2: LLM type-classification from page transcriptions (layout eval).

Per doc: merged p1(+p2) transcription -> IONOS mistral-small returns a JSON
verdict {type_guess, layout_form, confidence, evidence[], mislabeled}.
Label agreement (guess == class) is computed locally. Checkpointed JSONL
with resume, 3 retries with backoff, pacing. Never prints credentials.
Usage: python3 classify_transcriptions.py --workdir DIR [--limit N]
"""
import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import requests

sys.path.insert(0, "/home/agent/projects/riski")
from src import private  # noqa: E402

BASE = private.IO_SUMMARY_URL  # .../v1/chat/completions
HEADERS = {"Authorization": f"Bearer {private.IO_SUMMARY_KEY}",
           "Content-Type": "application/json"}
MODEL = private.IO_SUMMARY_MDL

DOC_TYPES = ["Antrag", "Beschlussvorlage", "Anfrage",
             "Änderungs-/Ergänzungsantrag", "Informationsvorlage",
             "Niederschrift", "Protokoll", "Beschluss",
             "Anlage", "other"]
MAX_CHARS = 12000

PROMPT_TMPL = (
    "Du erhältst die OCR-Transkription der ersten (ggf. zweiten) Seite(n) "
    "eines Dokuments der RIS-Karlsruhe (Gemeinderatsunterlage). Analysiere "
    "die sichtbare STRUKTUR des Dokuments (Kopfdaten/Formularfelder, "
    "Kopfdaten- oder Gremium-Tabellen, Brief-Betreff, Anwesenheitslisten, "
    "Sitzungsverlauf, Beschlussblöcke, Anhang-Charakter).\n"
    "Wähle den plausibelsten Dokumenttyp aus dieser Liste: "
    + ", ".join(DOC_TYPES) + "\n"
    "Antworte NUR mit einem JSON-Objekt (keine weiteren Worte):\n"
    '{"type_guess": "<einer der Typen>",\n'
    ' "layout_form": "form|letter|minutes|list|decision_block|other",\n'
    ' "confidence": <0.0-1.0>,\n'
    ' "evidence": ["<kurzer Beleg>", ...],\n'
    ' "mislabeled": <true|false|null>}\n'
    'Setze "mislabeled": true nur, wenn ein konkreter STRUKTURBELEG im Text '
    "zu der unten genannten Datenbank-Labelung im Widerspruch steht; null, "
    "wenn unklar.\n"
    "--- TRANSKRIPTION ---\n{doc}\n--- DATENBANK-LABEL: {label} ---"
)


def call_one(doc_text: str, label: str) -> tuple[str, dict]:
    payload = {
        "model": MODEL,
        "messages": [{"role": "user",
                      "content": PROMPT_TMPL.replace("{doc}", doc_text[:MAX_CHARS])
                                            .replace("{label}", label)}],
        "max_tokens": 700,
        "temperature": 0.0,
    }
    last_err = None
    for attempt in range(3):
        try:
            r = requests.post(BASE, headers=HEADERS, json=payload, timeout=180)
            if r.ok:
                text = r.json()["choices"][0]["message"]["content"]
                return "ok", {"raw": text, "http": r.status_code,
                              "usage": r.json().get("usage", {})}
            last_err = f"http {r.status_code}: {r.text[:200]}"
        except requests.RequestException as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep((4, 16, 64)[min(attempt, 2)])
    return "fail", {"error": last_err}


def parse_verdict(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    work = Path(args.workdir).expanduser()
    results = work / "results"
    out_path = results / "classification.jsonl"

    merged: dict[str, str] = {}
    with (results / "ocr_transcriptions.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("status") != "ok":
                continue
            merged[rec["oparlKey"]] = (merged.get(rec["oparlKey"], "") + "\n"
                                       + rec.get("text", ""))

    with (work / "manifest.csv").open(newline="", encoding="utf-8") as fh:
        manifest = list(csv.DictReader(fh))

    done: set[str] = set()
    if out_path.exists():
        with out_path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("status") == "ok":
                    done.add(rec["oparlKey"])

    todo = [r for r in manifest
            if r["oparlKey"] in merged and r["oparlKey"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"classify: {len(todo)} docs to run ({len(done)} done, "
          f"{len(manifest) - len(merged)} without transcription)", flush=True)

    counts = Counter()
    agrees = Counter()
    by_class = Counter()
    started = time.time()
    with out_path.open("a", encoding="utf-8") as out:
        for i, r in enumerate(todo):
            key, label = r["oparlKey"], r["class"]
            t0 = time.time()
            status, extra = call_one(merged[key], label)
            verdict = parse_verdict(extra.get("raw", "")) if status == "ok" else {}
            guess = verdict.get("type_guess", "")
            rec = {"oparlKey": key, "class": label, "status": status,
                   "guess": guess, "layout_form": verdict.get("layout_form", ""),
                   "confidence": verdict.get("confidence"),
                   "evidence": verdict.get("evidence", []),
                   "mislabeled": verdict.get("mislabeled"),
                   "agrees": (guess == label) if guess else None,
                   "seconds": round(time.time() - t0, 1),
                   **extra}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            counts[status] += 1
            by_class[label] += 1
            if rec.get("agrees"):
                agrees[label] += 1
            if (i + 1) % 10 == 0 or i + 1 == len(todo):
                el = time.time() - started
                print(f"[{i + 1}/{len(todo)}] ok={counts['ok']} "
                      f"fail={counts['fail']} elapsed={el / 60:.1f}min",
                      flush=True)
            if status != "fail":
                time.sleep(1.0)

    print(f"done: {dict(counts)}", flush=True)
    for label, n in by_class.items():
        print(f"  agree {label}: {agrees[label]}/{n}")
    return 1 if counts["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
