#!/usr/bin/env python3
"""Per-document layout-feature extraction from page transcriptions.

Input : <workdir>/results/ocr_transcriptions.jsonl  (status ok rows)
        <workdir>/manifest.csv
Output: <workdir>/results/layout_features.csv (one row per oparlKey)

Features are regex signals over merged page transcriptions — the
interpretable, LLM-free layer of the evaluation.
"""
import argparse
import csv
import json
import re
from pathlib import Path

SIG = {
    "antrag_box":        r"(?im)^.*\bm?(ANTRAG|BESCHLUSSVORLAGE)\b.*$",
    "vorlage_nr_field":  r"[Vv]orlage\s*(?:nrs?\.?|Nr\.)",
    "gremium_row":       r"(?i)\bGremium\b",
    "termin_row":        r"(?i)\bTermin\b",
    "oen_oene_cols":     r"(?m)[Nn]ö\b|[Öö]\s*[/|]\s*n",
    "top_count":         r"(?i)\bTOP\s*\d+",
    "top_count_raw":     r"(?i)TOP\s*\d+",
    "attendance":        r"(?i)\banwesend\b|Vorsitzende[rt]?|Schriftführer|Namensaufruf|Es\s+fehlten",
    "protokoll_series":  r"(?i)Protokollauszug|Wortprotokoll|Kurzprotokoll",
    "decision_words":    r"(?i)\bBeschluss\b|\bbeschlossen\b|\bBeschlussfassung\b|\bWortlaut\b",
    "beantragt_words":   r"(?i)\bbeantragt\b|\bAntrag auf\b|\bAnfrage\b|\bStellungnahme\b",
    "letter_betreff":    r"(?i)\bBetreff:",
    "letter_an":         r"(?im)^[Aa]n\s+den\b",
    "info_vorlage":      r"(?i)Informationsvorlage",
    "signature_lines":   r"(?i)Unterschrift|Der\s+(?:Ober)?Bürgermeister|Verteiler|\[Unterschrift\]",
    "stamps":            r"\[(?:Stempel|Unterschrift|QR[- ]Code|Logo)\]",
    "date_lines":        r"(?i)Datum\b",
    "haushalt_table":    r"(?i)THH\s*\d+|Haushaltsstelle|Budgetgruppe",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    args = ap.parse_args()
    work = Path(args.workdir).expanduser()
    results = work / "results"

    texts: dict[str, str] = {}
    pages: dict[str, int] = {}
    with (results / "ocr_transcriptions.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("status") != "ok":
                continue
            key = rec["oparlKey"]
            texts[key] = texts.get(key, "") + "\n" + rec.get("text", "")
            pages[key] = pages.get(key, 0) + 1

    with (work / "manifest.csv").open(newline="", encoding="utf-8") as fh:
        manifest = list(csv.DictReader(fh))
    keys = [r["oparlKey"] for r in manifest]

    with (results / "layout_features.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["oparlKey", "class", "pages", "chars"] + list(SIG)) 
        for key in keys:
            if key not in texts:
                continue
            t = texts[key]
            row = [key, next(r["class"] for r in manifest
                             if r["oparlKey"] == key),
                   pages.get(key, 0), len(t)]
            for name, pat in SIG.items():
                flags = 0 if name == "top_count_raw" else 0
                if name == "top_count":
                    row.append(len(re.findall(pat, t)))
                elif name == "stamps":
                    row.append(len(re.findall(pat, t)))
                else:
                    row.append(1 if re.search(pat, t) else 0)
            w.writerow(row)
    print(f"layout_features.csv: {sum(1 for k in keys if k in texts)} rows")
    missing = [k for k in keys if k not in texts]
    print(f"missing transcriptions: {len(missing)} {missing[:5]}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
