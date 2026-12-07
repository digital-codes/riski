#!/usr/bin/env python3
"""Aggregate the layout-eval results into analysis.json + a human report MD.

Inputs : results/classification.jsonl, results/layout_features.csv,
         manifest.csv (under --workdir)
Outputs: results/analysis.json, results/layout_eval_report.md,
         results/mislabeled_suspects.csv
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

FEATURES_DIGEST = ["antrag_box", "vorlage_nr_field", "gremium_row",
                   "termin_row", "oen_oene_cols", "top_count",
                   "attendance", "decision_words", "signature_lines"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    args = ap.parse_args()
    work = Path(args.workdir).expanduser()
    results = work / "results"

    verdicts = {}
    with (results / "classification.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("status") == "ok":
                verdicts[rec["oparlKey"]] = rec

    with (work / "manifest.csv").open(newline="", encoding="utf-8") as fh:
        manifest = {r["oparlKey"]: r for r in csv.DictReader(fh)}

    feats = {}
    with (results / "layout_features.csv").open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            feats[r["oparlKey"]] = r

    classes = sorted({r["class"] for r in manifest.values()})
    confusion = defaultdict(Counter)          # class -> guess Counter
    per_class = {}
    suspects = []
    for key, v in verdicts.items():
        label = manifest[key]["class"]
        guess = v.get("guess", "")
        confusion[label][guess] += 1
        conf = v.get("confidence")
        mis_flag = v.get("mislabeled") is True
        strong_disagree = bool(guess) and guess != label and \
            isinstance(conf, (int, float)) and conf >= 0.6
        if mis_flag or (strong_disagree and not v.get("agrees")):
            suspects.append({
                "oparlKey": key, "class": label, "guess": guess,
                "confidence": conf, "mislabeled_llm": mis_flag,
                "evidence": v.get("evidence", [])[:3],
                "name": manifest[key]["name"],
            })

    for cls in classes:
        rows = [k for k, r in manifest.items() if r["class"] == cls]
        n_verd = sum(1 for k in rows if k in verdicts)
        agree = sum(1 for k in rows
                    if verdicts.get(k, {}).get("agrees"))
        forms = Counter(verdicts[k].get("layout_form", "?")
                        for k in rows if k in verdicts)
        confs = [verdicts[k].get("confidence") for k in rows
                 if isinstance(verdicts.get(k, {}).get("confidence"),
                               (int, float))]
        per_class[cls] = {
            "docs": n_verd,
            "label_agreement": round(agree / n_verd, 2) if n_verd else None,
            "mean_confidence": round(sum(confs) / len(confs), 2)
                               if confs else None,
            "layout_form_distribution": dict(forms),
        }

    # feature pivot per class (share/avg from layout_features.csv)
    feat_pivot = {}
    for cls in classes:
        rs = [feats[k] for k, r in manifest.items()
              if r["class"] == cls and k in feats]
        if not rs:
            continue
        feat_pivot[cls] = {f: round(sum(float(r[f]) for r in rs) / len(rs), 2)
                           for f in FEATURES_DIGEST}

    analysis = {"n_docs": len(verdicts), "per_class": per_class,
                "confusion": {c: dict(ctr) for c, ctr in confusion.items()},
                "feature_pivot": feat_pivot,
                "n_suspects": len(suspects)}
    (results / "analysis.json").write_text(
        json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")

    with (results / "mislabeled_suspects.csv").open(
            "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["oparlKey", "class", "guess", "confidence",
                    "mislabeled_llm", "name", "evidence"])
        for s in suspects:
            w.writerow([s["oparlKey"], s["class"], s["guess"],
                        s["confidence"], s["mislabeled_llm"], s["name"],
                        " | ".join(s["evidence"])])

    md = ["# Layout-eval: PDF first-2-pages vs file-type labels (n=%d)\n"
          % len(verdicts)]
    md.append("## Per-class label agreement\n")
    md.append("| class | docs | LLM label agreement | mean conf | dominant layout_form |")
    md.append("|---|---|---|---|---|")
    for cls in classes:
        pc = per_class.get(cls, {})
        md.append(f"| {cls} | {pc.get('docs', 0)} | {pc.get('label_agreement')} |"
                  f" {pc.get('mean_confidence')} | {pc.get('layout_form_distribution')} |")
    md.append("\n## Feature signals per class (regex layer, share/avg 0-1)\n")
    md.append("| class | " + " | ".join(FEATURES_DIGEST) + " |")
    md.append("|---" * (len(FEATURES_DIGEST) + 1) + "|")
    for cls in classes:
        fp = feat_pivot.get(cls, {})
        md.append(f"| {cls} | "
                  + " | ".join(str(fp.get(f, "")) for f in FEATURES_DIGEST)
                  + " |")
    md.append("\n## Suspected bogus labels (strong disagreement and/or LLM mislabeled=true)\n")
    md.append(f"count: {len(suspects)}\n")
    for s in suspects:
        ev = "; ".join(s["evidence"])[:220]
        md.append(f"- `{s['oparlKey']}` **{s['class']}** -> guess "
                  f"**{s['guess']}** (conf {s['confidence']}, "
                  f"mislabeled={s['mislabeled_llm']}) — {s['name'][:80]}\n"
                  f"  evidence: {ev}")
    (results / "layout_eval_report.md").write_text(
        "\n".join(md), encoding="utf-8")
    print(f"analysis written: n_docs={len(verdicts)}, suspects={len(suspects)}")
    for cls in classes:
        pc = per_class.get(cls, {})
        print(f"  {cls}: agreement={pc.get('label_agreement')} conf={pc.get('mean_confidence')}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
