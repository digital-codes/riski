#!/usr/bin/env python3
"""Compare LightOnOCR-2 (IONOS, plain transcript) vs LightOnOCR-3
(grounding mode) for the same doc/page set. Writes results/v3_comparison.md
plus results/v3_vs_v2_metrics.json in the v3 workdir.
"""
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path("/home/agent/projects/riski/tmp/layout_eval")
V3 = BASE / "v3"
RES = V3 / "results"

ANTRAG_TABLE = re.compile(r"<th[^>]*>ANTRAG</th>|ANTRAG</th>|>\s*ANTRAG\s*<", re.I)
BESCHL_TABLE = re.compile(r"BESCHLUSSVORLAGE", re.I)
TOP_RE = re.compile(r"\bTOP\s*\.?\s*\d+", re.I)
SIG_RE = re.compile(r"\bgez\.?", re.I)
LABEL_HIST = re.compile(r"!\[([a-z_]+)\]\(")


def load_tsv(path):
    rows = []
    if path.is_file():
        rows = list(csv.DictReader(open(path, encoding="utf-8")))
    return rows


def page_label_hist(labels):
    h = Counter(LABEL_HIST.findall(labels)) if labels else Counter()
    return h


def main() -> None:
    v3_pages = [json.loads(l) for l in
                open(RES / "ocr_transcriptions.jsonl", encoding="utf-8")]

    # v2 per-page texts
    v2_pages = {}
    for base in (BASE, BASE / "r2"):
        p = base / "results" / "ocr_transcriptions.jsonl"
        if not p.is_file():
            continue
        for l in open(p, encoding="utf-8"):
            r = json.loads(l)
            v2_pages[(str(r["oparlKey"]), int(r["page"]))] = r

    docs = {r["oparlKey"]: r["class"] for r in
            csv.DictReader(open(V3 / "manifest.csv", encoding="utf-8"))}

    # ---- per-page signal coverage: v2 regex-style vs v3 explicit blocks ---
    sig = defaultdict(lambda: {"v2": 0, "v3": 0})
    n = 0
    for r in v3_pages:
        key = str(r["oparlKey"])
        v2 = v2_pages.get((key, int(r["page"])))
        if v2 is None or v2.get("status") != "ok":
            continue
        n += 1
        t2 = v2["text"]
        t3 = r["text"]
        checks = [
            ("antrag_form_table", bool(ANTRAG_TABLE.search(t2)),
             bool(ANTRAG_TABLE.search(t3))),
            ("beschluss_table", bool(BESCHL_TABLE.search(t2)),
             bool(BESCHL_TABLE.search(t3))),
            ("top_markers", bool(TOP_RE.search(t2)), bool(TOP_RE.search(t3))),
            ("signature", bool(SIG_RE.search(t2)), bool(SIG_RE.search(t3))),
            ("logo_or_stamp_layout", False,
             "[image](" in t3 or "[header_image](" in t3),
            ("table_block", False, "[table](" in t3),
        ]
        for name, a, b in checks:
            if a:
                sig[name]["v2"] += 1
            if b:
                sig[name]["v3"] += 1

    # ---- grounding label histogram per class -----------------------------
    hist_cls = defaultdict(Counter)
    for r in v3_pages:
        hist_cls[docs.get(r["oparlKey"], "?")].update(r["labels"])

    # ---- tokens/seconds ---------------------------------------------------
    agg = Counter()
    for r in v3_pages:
        agg["pages"] += 1
        agg["sec"] += r["seconds"]
        agg["tok"] += r["usage"]["completion_tokens"]
    for t2 in v2_pages.values():
        agg["v2_tok"] += t2.get("usage", {}).get("completion_tokens", 0)

    out = RES / "v3_vs_v2_metrics.json"
    metrics = {
        "pages_compared": n,
        "signals": {k: dict(v) for k, v in sig.items()},
        "label_hist_per_class": {k: dict(v) for k, v in hist_cls.items()},
        "v3_totals": {"pages": agg["pages"], "sec": round(agg["sec"], 1),
                      "tok": agg["tok"]},
    }
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    md = ["# OCR model comparison: LightOnOCR-2-1B (IONOS) vs LightOnOCR-3-1B"
          " (HF Jobs grounding)", "",
          f"Pages compared: **{n}** (docs {len(docs)}), pages v3-only:"
          f" {agg['pages']}", "",
          "## Signal capture per page (v2 = regex on plain transcript,"
          " v3 = explicit grounded blocks)", "",
          "| signal | v2 | v3 |", "|---|---|---|"]
    for k, v in sig.items():
        md.append(f"| {k} | {v['v2']} | {v['v3']} |")
    md += ["", "## Grounding label histogram per class (v3)", "",
           "| class | " + " | ".join(sorted({l for h in hist_cls.values()
                                             for l in h})) + " |",
           "|---|" + "---|" * len({l for h in hist_cls.values() for l in h})]
    labels = sorted({l for h in hist_cls.values() for l in h})
    for cls, h in sorted(hist_cls.items()):
        md.append("| " + cls + " | " + " | ".join(str(h.get(l, 0))
                                                  for l in labels) + " |")
    md += ["", f"## Throughput", "",
           f"- v3: {agg['pages']} pages, {agg['sec']:.0f}s total"
           f" ({agg['sec'] / max(agg['pages'], 1):.1f} s/page),"
           f" {agg['tok']} completion tokens",
           f"- v2 comparable pages: {len(v2_pages)},"
           f" {agg['v2_tok']} completion tokens (IONOS ~4.3 s/page)"]
    (RES / "v3_comparison.md").write_text("\n".join(md), encoding="utf-8")
    print("v3 comparison written:", RES / "v3_comparison.md")
    print("\n".join(md[:40]))
    return None


if __name__ == "__main__":
    main()
